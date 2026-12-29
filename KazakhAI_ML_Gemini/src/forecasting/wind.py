"""
The wind and the ice over the Caspian for the days of a forecast, from NOAA's weather model GFS.

The future comes from the newest run that is complete, and the past from the run closest to each
hour. Both are brought onto a grid in metres (EPSG:32639), so that moving oil is simple there.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import List, Tuple

import numpy as np
from rasterio.warp import transform
from scipy import ndimage

from src.area.area import CRS
from src.detection.conditions import (ADDRESS, EARLIER_RUNS, RUN_EVERY, ConditionsError, WeatherNotReady, find_fields,
                                      nearest_sea, read_fields)

STEP = timedelta(hours=3)                                   # GFS has every third hour up to 16 days ahead
LEFT, BOTTOM, RIGHT, TOP = 140_000, 4_030_000, 840_000, 5_250_000   # the whole Caspian, in metres
GRID_M = 20_000                                             # a little finer than the model
WEST, SOUTH, EAST, NORTH = 45.0, 35.0, 56.0, 48.0
MIDDLE = 51.0                                               # the longitude where north on the grid is true north
RUNS_TO_TRY = 4
AT_ONCE = 8


@dataclass(frozen=True)
class Wind:
    """Wind in m/s towards the east and the north of the grid, and the share of ice. By time, row and column."""

    start: datetime
    east: np.ndarray
    north: np.ndarray
    ice: np.ndarray
    newest_run: datetime

    @property
    def source(self) -> str:
        return f"NOAA GFS, run of {self.newest_run:%Y-%m-%d %H}:00 UTC"

    def _values(self, fields: Tuple[np.ndarray, ...], when: datetime, x: np.ndarray, y: np.ndarray) -> List[np.ndarray]:
        time = (when - self.start) / STEP
        if not 0 <= time <= len(self.east) - 1:
            raise ValueError("The wind was not read for this time.")
        places = np.array([np.full(np.shape(x), time), (TOP - y) / GRID_M, (x - LEFT) / GRID_M])
        return [ndimage.map_coordinates(field, places, order=1, mode="nearest") for field in fields]

    def at(self, when: datetime, x: np.ndarray, y: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        east, north = self._values((self.east, self.north), when, x, y)
        return east, north

    def ice_at(self, when: datetime, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        return self._values((self.ice,), when, x, y)[0]


def wind_for(start: datetime, hours: int, known_at: datetime) -> Wind:
    """The wind from `start` on for `hours`, as it was known at `known_at`."""
    first = _floor(start, STEP)
    count = int(np.ceil((start + timedelta(hours=hours) - first) / STEP)) + 1
    moments = [first + number * STEP for number in range(count)]
    newest = _newest_run(moments[-1], known_at)
    with ThreadPoolExecutor(AT_ONCE) as pool:
        fields = list(pool.map(lambda moment: _hour(moment, min(_floor(moment, RUN_EVERY), newest)), moments))
    east, north, ice = (np.stack(part) for part in zip(*fields))
    return Wind(first, east, north, ice, newest)


def _floor(moment: datetime, step: timedelta) -> datetime:
    midnight = moment.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + (moment - midnight) // step * step


def _newest_run(last: datetime, known_at: datetime) -> datetime:
    """The newest run that already has the last hour. NOAA writes a run hour by hour, so then all others are there."""
    run = _floor(min(last, known_at), RUN_EVERY)
    for back in range(RUNS_TO_TRY):
        if find_fields(_address(run - back * RUN_EVERY, last)):
            return run - back * RUN_EVERY
    raise WeatherNotReady(f"NOAA has no wind up to {last:%Y-%m-%d %H}:00 UTC yet.")


def _address(run: datetime, moment: datetime) -> str:
    return ADDRESS.format(run=run, hour=int((moment - run) / timedelta(hours=1)))


@lru_cache(maxsize=400)      # a week has 57 hours, and other slicks of the same days need the same ones
def _hour(moment: datetime, run: datetime) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Wind to the east and to the north of the grid, and ice, at one hour."""
    for back in range(EARLIER_RUNS + 1):
        address = _address(run - back * RUN_EVERY, moment)
        places = find_fields(address)
        if places:
            break
    else:
        raise WeatherNotReady(f"NOAA has no wind for {moment:%Y-%m-%d %H}:00 UTC.")
    fields, grid = read_fields(address, places)
    (left, top), (right, bottom) = ~grid @ (WEST, NORTH), ~grid @ (EAST, SOUTH)
    rows, columns = slice(int(top), int(np.ceil(bottom))), slice(int(left), int(np.ceil(right)))
    if left < 0 or top < 0 or bottom > fields["east"].shape[0] or right > fields["east"].shape[1]:
        raise ConditionsError("The weather file does not cover the Caspian.")
    nearest = nearest_sea(fields["land"][rows, columns])
    longitude, latitude, turn = _nodes()
    column, row = ~grid @ (longitude, latitude)
    places_in = np.array([row - 0.5 - rows.start, column - 0.5 - columns.start])     # values belong to the middle of a square
    east, north, ice = (ndimage.map_coordinates(fields[name][rows, columns][nearest], places_in, order=1, mode="nearest")
                        .astype(np.float32) for name in ("east", "north", "ice"))
    result = (east * np.cos(turn) - north * np.sin(turn), east * np.sin(turn) + north * np.cos(turn), ice)
    for values in result:
        values.setflags(write=False)
    return result


@lru_cache(maxsize=1)
def _nodes() -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Longitude and latitude of the grid's points, and how far true north is turned to the left there, in radians."""
    x, y = np.meshgrid(np.arange(LEFT, RIGHT + 1, GRID_M), np.arange(TOP, BOTTOM - 1, -GRID_M))
    longitude, latitude = (np.array(values).reshape(x.shape) for values in transform(CRS, "EPSG:4326", x.ravel(), y.ravel()))
    return longitude, latitude, np.radians(longitude - MIDDLE) * np.sin(np.radians(latitude))
