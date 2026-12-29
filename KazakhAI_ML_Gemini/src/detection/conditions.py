"""
Wind and ice over the Caspian at the time of a radar image.

They come from NOAA's weather model GFS, in squares of a quarter of a degree (about 28 km).
NOAA publishes it for any use, without a login, four times a day. A file has hundreds of
fields, so only the few that are needed are downloaded, by their place in the file.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

import numpy as np
import requests
from affine import Affine
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from rasterio.warp import transform
from rasterio.windows import Window
from scipy import ndimage

from src.area.area import CRS, Bounds

ADDRESS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{run:%Y%m%d}/{run:%H}/atmos/gfs.t{run:%H}z.pgrb2.0p25.f{hour:03}"
FIELDS = {"east": "UGRD:10 m above ground", "north": "VGRD:10 m above ground",
          "land": "LAND:surface", "ice": "ICEC:surface"}
RUN_EVERY = timedelta(hours=6)
# How many runs to look back when the newest is not there yet. An older run forecast the same hour.
EARLIER_RUNS = 2
TIMEOUT = (10, 60)        # seconds to connect, seconds to answer
STRONGEST_WIND_MS = 100   # more than that means that the file was misread
PLACE_EVERY_M = 2000      # how finely the model's squares are looked up


class ConditionsError(RuntimeError):
    """The weather could not be read. The message is safe to show and to log."""


class WeatherNotReady(ConditionsError):
    """The weather is not there yet, or the service is away. A later try may work."""


class NoWind(WeatherNotReady):
    """The service answered that it has no wind for this time. For an old slick that will not change."""


@dataclass(frozen=True)
class Conditions:
    """One hour of the model. On land the values are those of the nearest sea."""

    wind_ms: np.ndarray
    ice_share: np.ndarray
    transform: Affine     # from column and row to longitude and latitude
    source: str

    def on_grid(self, bounds: Bounds, step_m: int) -> Tuple[np.ndarray, np.ndarray]:
        """Wind and ice for each square of `step_m` in `bounds` (EPSG:32639), north first."""
        left, bottom, right, top = bounds
        height, width = int(top - bottom) // step_m, int(right - left) // step_m
        block = PLACE_EVERY_M // step_m
        x, y = np.meshgrid(left + (np.arange(-(-width // block)) + 0.5) * PLACE_EVERY_M,
                           top - (np.arange(-(-height // block)) + 0.5) * PLACE_EVERY_M)
        longitude, latitude = transform(CRS, "EPSG:4326", x.ravel(), y.ravel())
        column, row = ~self.transform @ (np.array(longitude), np.array(latitude))
        places = np.array([row - 0.5, column - 0.5])       # values belong to the middle of a square
        if (places < 0).any() or (places.max(axis=1) > np.array(self.wind_ms.shape) - 1).any():
            raise ConditionsError("The weather file does not cover the image.")

        def fill(values: np.ndarray) -> np.ndarray:
            found = ndimage.map_coordinates(values, places, order=1).reshape(x.shape).astype(np.float32)
            return found.repeat(block, axis=0).repeat(block, axis=1)[:height, :width]

        return fill(self.wind_ms), fill(self.ice_share)


def conditions_at(when: datetime) -> Conditions:
    """The model's values for the full hour nearest to `when`."""
    hour = (when.astimezone(timezone.utc) + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
    newest = hour.replace(hour=hour.hour // 6 * 6)
    for back in range(EARLIER_RUNS + 1):
        run = newest - back * RUN_EVERY
        ahead = int((hour - run).total_seconds() // 3600)
        address = ADDRESS.format(run=run, hour=ahead)
        places = find_fields(address)
        if places:
            return _read(address, places, f"NOAA GFS, run of {run:%Y-%m-%d %H}:00 UTC, hour {ahead}")
    raise WeatherNotReady(f"NOAA has no weather for {hour:%Y-%m-%d %H}:00 UTC yet.")


def _get(address: str, part: Optional[str] = None) -> requests.Response:
    try:
        answer = requests.get(address, headers={"Range": f"bytes={part}"} if part else {}, timeout=TIMEOUT, stream=True)
        if answer.status_code in (200, 206, 403, 404):
            if part and answer.status_code != 206:
                answer.close()                     # it would send the whole file, 500 MB
            else:
                answer.content                     # read it here, where a broken connection is caught
            return answer
    except requests.RequestException as exc:
        raise WeatherNotReady(f"NOAA's weather service did not answer: {type(exc).__name__}") from None
    raise WeatherNotReady(f"NOAA's weather service answered HTTP {answer.status_code}")


def find_fields(address: str) -> Optional[Dict[str, str]]:
    """Where each needed field is in the file, or None if the file is not complete yet."""
    answer = _get(address + ".idx")
    if answer.status_code != 200:
        return None
    lines = [line.split(":") for line in answer.text.splitlines() if line.count(":") >= 5]
    starts = [int(line[1]) for line in lines] + [None]
    places = {}
    for line, start, following in zip(lines, starts, starts[1:]):
        places[":".join(line[3:5])] = f"{start}-{'' if following is None else following - 1}"
    if any(field not in places for field in FIELDS.values()):
        return None
    return {name: places[field] for name, field in FIELDS.items()}


def read_fields(address: str, places: Dict[str, str],
                box: Optional[Tuple[float, float, float, float]] = None) -> Tuple[Dict[str, np.ndarray], Affine]:
    """The named fields of a file, and where their squares are. Impossible values are an error.

    They are of the whole world, or only of the squares that `box` (west, south, east, north) touches.
    """
    fields, grid = {}, None
    for name, part in places.items():
        answer = _get(address, part)
        if answer.status_code != 206:
            raise ConditionsError("NOAA's weather service did not send the part of a file that was asked for.")
        try:
            with MemoryFile(answer.content) as memory, memory.open() as file:
                place = file.shape, file.transform
                window = box and _window(box, *place)
                fields[name] = file.read(1, window=window)
        except RasterioError:
            raise ConditionsError("The weather file is damaged.") from None
        grid = grid or place
        if place != grid:
            raise ConditionsError("The fields of the weather file do not fit together.")
    wind, ice = np.hypot(fields["east"], fields["north"]), fields["ice"]
    if not (np.isfinite(wind).all() and wind.max() <= STRONGEST_WIND_MS and 0 <= ice.min() <= ice.max() <= 1):
        raise ConditionsError("The weather file has impossible values.")
    return fields, grid[1] @ Affine.translation(window.col_off, window.row_off) if box else grid[1]


def _window(box: Tuple[float, float, float, float], shape: Tuple[int, int], grid: Affine) -> Window:
    west, south, east, north = box
    (left, top), (right, bottom) = ~grid @ (west, north), ~grid @ (east, south)
    if left < 0 or top < 0 or bottom > shape[0] or right > shape[1]:
        raise ConditionsError("The weather file does not cover the place.")
    return Window.from_slices((int(top), int(np.ceil(bottom))), (int(left), int(np.ceil(right))))


def nearest_sea(land: np.ndarray) -> Tuple[np.ndarray, ...]:
    """For each square the row and column of the nearest one at sea, where the wind is not slowed by the land."""
    if (land >= 0.5).all():
        raise ConditionsError("The weather file has impossible values.")
    return tuple(ndimage.distance_transform_edt(land >= 0.5, return_distances=False, return_indices=True))


def _read(address: str, places: Dict[str, str], source: str) -> Conditions:
    fields, grid = read_fields(address, places)
    nearest = nearest_sea(fields["land"])
    return Conditions(wind_ms=np.hypot(fields["east"], fields["north"])[nearest], ice_share=fields["ice"][nearest],
                      transform=grid, source=source)
