"""
Where oil on the sea can go in the next seven days.

Nobody measures the currents of the Caspian, so there is not one track but many runs. Each run has
its own guess of how strongly the wind moves the oil, how far to the right of the wind, and what
the current is. What most runs agree on is likely, and what few of them do is possible.

Places are in metres, EPSG:32639. Arrays are by run and by particle.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from rasterio.features import bounds, rasterize, shapes
from rasterio.transform import from_origin
from rasterio.warp import transform_geom

from src.area.area import CRS
from src.forecasting.coast import CELL_M, LEFT, SEA, TOP, Coast, whole_coast
from src.forecasting.settings import FRAME_EVERY, SETTINGS
from src.forecasting.wind import Wind

HOURS = 168
FRAMES = tuple(range(0, 72, FRAME_EVERY)) + tuple(range(72, HOURS + 1, 24))
LONGEST_MOVE_M = CELL_M / 2         # between two looks at the map, so that nothing jumps over a spit
ZONES = 64                          # a square of the map says with one bit for each zone if it belongs to it
START_CELLS = 2000                  # a slick is drawn with at most so many squares in each direction
AREA_M = 1000                       # the squares of the likely and the possible area


class NoSeaNearby(Exception):
    """The slick lies too far from the sea of our map."""


@dataclass(frozen=True)
class Drift:
    start: datetime
    hours: Tuple[int, ...]
    x: np.ndarray                   # by hour, run and particle. Oil on the shore stays where it landed
    y: np.ndarray
    landed_hour: np.ndarray         # endless if it never landed
    zone_hours: np.ndarray          # by zone, run and particle: when it was first there
    ashore_x: np.ndarray            # parts of the slick that lie on the shore already
    ashore_y: np.ndarray

    @property
    def landed(self) -> np.ndarray:
        return np.isfinite(self.landed_hour)

    def at(self, hour: float) -> datetime:
        return self.start + timedelta(hours=hour)

    def landed_by(self, hour: float) -> np.ndarray:
        return self.landed_hour <= hour


@dataclass(frozen=True)
class Area:
    outline: Optional[Dict[str, Any]]       # GeoJSON, longitude and latitude. None if (nearly) all of the oil is on land
    km2: float


def drift(outlines: List[Dict[str, Any]], start: datetime, wind: Wind, coast: Optional[Coast] = None, seed: int = 0,
          settings: Dict[str, Any] = SETTINGS["drift"], zones: Optional[np.ndarray] = None) -> Drift:
    """Moves the oil inside `outlines` (GeoJSON, longitude and latitude) from `start` on."""
    coast = coast or whole_coast()
    random = np.random.default_rng(seed)
    first_x, first_y, ashore = _first_places(outlines, coast, random, settings)
    size = (settings["runs"], len(first_x))
    x, y = np.tile(first_x, (size[0], 1)), np.tile(first_y, (size[0], 1))
    share = random.uniform(*settings["wind_share"], (size[0], 1))
    turn = np.radians(random.uniform(*settings["turn_right_degrees"], (size[0], 1)))
    current_x, current_y = random.normal(0, 1, (2, size[0], 1)) * settings["unknown_current_ms"]

    step_s = settings["step_minutes"] * 60
    spread_m = np.sqrt(2 * settings["spread_m2_s"] * step_s)
    landed_hour = np.full(size, np.inf, np.float32)
    zone_hours = np.full((ZONES if zones is not None else 0, *size), np.inf, np.float32)
    _note_zones(zones, zone_hours, coast, x, y, np.isinf(landed_hour), 0)
    frames = [(x.copy(), y.copy())]
    for step in range(1, HOURS * 3600 // step_s + 1):
        hour = step * step_s / 3600
        east, north = wind.at(start + timedelta(seconds=(step - 0.5) * step_s), x, y)
        move_x = (share * (east * np.cos(turn) + north * np.sin(turn)) + current_x) * step_s
        move_y = (share * (north * np.cos(turn) - east * np.sin(turn)) + current_y) * step_s
        move_x, move_y = move_x + random.normal(0, spread_m, size), move_y + random.normal(0, spread_m, size)
        parts = max(1, int(np.ceil(np.hypot(move_x, move_y).max() / LONGEST_MOVE_M)))
        for _ in range(parts):
            moving = np.isinf(landed_hour)
            x, y = np.where(moving, x + move_x / parts, x), np.where(moving, y + move_y / parts, y)
            _note_zones(zones, zone_hours, coast, x, y, moving, hour)
            landed_hour[moving & (coast.kind_at(x, y) != SEA)] = hour
        if hour in FRAMES:
            frames.append((x.copy(), y.copy()))
    return Drift(start, FRAMES, *(np.stack(values) for values in zip(*frames)), landed_hour, zone_hours, *ashore)


def possible_area(result: Drift, hour: int, share: float, coast: Optional[Coast] = None) -> Area:
    """The part of the sea where each piece of oil that still floats is with a chance of `share`.

    Such an area may miss 1 - `share` of the runs. So a piece that floats in no more than those has none.
    """
    coast = coast or whole_coast()
    height, width = (length // (AREA_M // CELL_M) for length in coast.kinds.shape)
    frame = result.hours.index(hour)
    area = np.zeros((height, width), bool)
    floats = ~result.landed_by(hour)
    for particle in np.flatnonzero((floats.mean(axis=0) > 1 - share) & (floats.sum(axis=0) > 1)):
        runs = floats[:, particle]
        places = np.stack([result.x[frame, runs, particle], result.y[frame, runs, particle]])
        middle = places.mean(axis=1, keepdims=True)
        # The runs lie in an ellipse. It is as wide as one square at least.
        spread = np.cov(places) + np.eye(2) * (AREA_M / 2) ** 2
        inverse = np.linalg.inv(spread)

        def away(points: np.ndarray) -> np.ndarray:
            return np.einsum("i...,ij,j...->...", points, inverse, points)

        limit = np.quantile(away(places - middle), share)
        reach = np.sqrt(limit * np.diag(spread))
        first_row, first_column = (max(int(v), 0) for v in ((TOP - middle[1, 0] - reach[1]) // AREA_M,
                                                           (middle[0, 0] - reach[0] - LEFT) // AREA_M))
        last_row, last_column = (max(int(v) + 1, 0) for v in ((TOP - middle[1, 0] + reach[1]) // AREA_M,
                                                             (middle[0, 0] + reach[0] - LEFT) // AREA_M))
        part = area[first_row:last_row, first_column:last_column]
        rows, columns = np.indices(part.shape)
        grid = np.stack([LEFT + (columns + first_column + 0.5) * AREA_M, TOP - (rows + first_row + 0.5) * AREA_M])
        part |= away(grid - middle[:, :, None]) <= limit
        row, column = int((TOP - middle[1, 0]) // AREA_M), int((middle[0, 0] - LEFT) // AREA_M)
        if 0 <= row < height and 0 <= column < width:
            area[row, column] = True
    area &= (coast.kinds[:height * 2, :width * 2] == SEA).reshape(height, 2, width, 2).any(axis=(1, 3))
    if not area.any():
        return Area(None, 0.0)
    place = from_origin(LEFT, TOP, AREA_M, AREA_M)
    outlines = [shape["coordinates"] for shape, _ in shapes(area.astype(np.uint8), mask=area, transform=place)]
    outline = transform_geom(CRS, "EPSG:4326", {"type": "MultiPolygon", "coordinates": outlines}, precision=3)
    return Area(outline, float(area.sum()) * (AREA_M / 1000) ** 2)


def _first_places(outlines: List[Dict[str, Any]], coast: Coast, random: np.random.Generator,
                  settings: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray, Tuple[np.ndarray, np.ndarray]]:
    """Random places inside the slick, all of them at sea, and the ones that were on the shore."""
    pieces = [transform_geom("EPSG:4326", CRS, outline) for outline in outlines]
    boxes = np.array([bounds(piece) for piece in pieces])
    (left, bottom), (right, top) = boxes[:, :2].min(axis=0), boxes[:, 2:].max(axis=0)
    cell = max(right - left, top - bottom, 1) / START_CELLS
    size = int(np.ceil((top - bottom) / cell)) or 1, int(np.ceil((right - left) / cell)) or 1
    inside = rasterize(pieces, out_shape=size, transform=from_origin(left, top, cell, cell), all_touched=True)
    rows, columns = np.nonzero(inside)
    chosen = random.integers(0, len(rows), settings["particles"])
    x = left + (columns[chosen] + random.uniform(0, 1, len(chosen))) * cell
    y = top - (rows[chosen] + random.uniform(0, 1, len(chosen))) * cell

    dry = coast.kind_at(x, y) != SEA
    ashore = x[dry], y[dry]
    kept = np.ones(len(x), bool)
    for number in np.flatnonzero(dry):
        sea = coast.nearest_sea(x[number], y[number], settings["nearest_sea_km"] * 1000)
        if sea is None:
            kept[number] = False
        else:
            x[number], y[number] = sea
    if not kept.any():
        raise NoSeaNearby(f"The slick lies more than {settings['nearest_sea_km']} km from the sea of our map.")
    return x[kept], y[kept], ashore


def _note_zones(zones: Optional[np.ndarray], zone_hours: np.ndarray, coast: Coast, x: np.ndarray, y: np.ndarray,
                moving: np.ndarray, hour: float) -> None:
    """Writes down the hour for each zone that a particle is in for the first time."""
    if zones is None:
        return
    rows, columns = coast.squares(x, y)
    inside = moving & (rows >= 0) & (rows < zones.shape[0]) & (columns >= 0) & (columns < zones.shape[1])
    bits = np.zeros(x.shape, np.uint64)
    bits[inside] = zones[rows[inside], columns[inside]]
    everything = int(np.bitwise_or.reduce(bits, axis=None))
    for zone in range(ZONES):
        if everything >> zone & 1:
            there = bits >> np.uint64(zone) & np.uint64(1) == 1
            zone_hours[zone][there] = np.minimum(zone_hours[zone][there], hour)
