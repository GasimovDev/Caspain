"""
The watched area: which part of the sea we look at, and which part an image covers.

Everything is on one fixed grid of 40 m pixels in EPSG:32639 (metres, UTM zone 39), so
pixels of different images line up. `sea_mask.tif` is built by tools/build_sea_mask.py
from ESA WorldCover 2021.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform
from rasterio.windows import Window, from_bounds

FOLDER = Path(__file__).resolve().parent
CRS = "EPSG:32639"
GRID_M = 40
READ_CACHE = 32 * 2 ** 20       # bytes. rasterio keeps so much of an image file in memory, otherwise 5% of the server's
MIN_SEA_KM2 = 25.0
# The outline in the catalogue is rounded, so look a little beyond it.
MARGIN_M = 2000
NEAR_SHORE = 2  # in sea_mask.tif: 0 is not watched, 1 is sea, 2 is sea near the shore

Bounds = Tuple[float, float, float, float]  # left, bottom, right, top in metres


@dataclass(frozen=True)
class Extent:
    """The watched sea under one image."""

    bounds: Bounds
    area_km2: float


@lru_cache(maxsize=1)
def watched_area() -> Dict[str, Any]:
    """The outline of the watched area as GeoJSON, longitude and latitude."""
    return json.loads((FOLDER / "watch_area.geojson").read_text(encoding="utf-8"))


def _levels(bounds: Bounds) -> np.ndarray:
    with rasterio.open(FOLDER / "sea_mask.tif") as file:
        window = from_bounds(*bounds, transform=file.transform)
        window = Window(*(round(v) for v in (window.col_off, window.row_off, window.width, window.height)))
        return file.read(1, window=window, boundless=True, fill_value=0)


def sea_mask(bounds: Bounds) -> np.ndarray:
    """True for each pixel of `bounds` that is watched sea. The first row is the north."""
    return _levels(bounds) > 0


def near_shore(bounds: Bounds, step_m: int) -> np.ndarray:
    """True for each square of `step_m` where the watched sea is under 3 km from the mainland or
    a large island. Platforms and small islands do not count, because oil next to them is of
    interest."""
    step = step_m // GRID_M
    zone = _levels(bounds)[::step, ::step] == NEAR_SHORE
    height, width = int(bounds[3] - bounds[1]) // step_m, int(bounds[2] - bounds[0]) // step_m
    return zone[:height, :width]


def _to_metres(ring: List[List[float]]) -> List[Tuple[float, float]]:
    """Projects a ring. Long edges are cut up first, because they are curved in metres."""
    points = np.array(ring, dtype=float)[:, :2]
    steps = np.linspace(0, 1, 20, endpoint=False)[:, None]
    dense = np.vstack([a + (b - a) * steps for a, b in zip(points[:-1], points[1:])] + [points[-1:]])
    return list(zip(*transform("EPSG:4326", CRS, dense[:, 0], dense[:, 1])))


def sea_part(footprint: Dict[str, Any]) -> Optional[Extent]:
    """The watched sea under a footprint, or None if there is less than MIN_SEA_KM2 of it."""
    polygons = footprint["coordinates"] if footprint["type"] == "MultiPolygon" else [footprint["coordinates"]]
    shape = {"type": "MultiPolygon", "coordinates": [[_to_metres(ring) for ring in p] for p in polygons]}
    with rasterio.open(FOLDER / "sea_mask.tif") as file:
        area = file.bounds
    xs, ys = zip(*(point for polygon in shape["coordinates"] for ring in polygon for point in ring))
    left, bottom = max(min(xs), area.left), max(min(ys), area.bottom)
    right, top = min(max(xs), area.right), min(max(ys), area.top)
    if left >= right or bottom >= top:
        return None

    left, bottom = left // GRID_M * GRID_M, bottom // GRID_M * GRID_M
    right, top = -(-right // GRID_M) * GRID_M, -(-top // GRID_M) * GRID_M
    sea = sea_mask((left, bottom, right, top))
    sea &= rasterize([shape], out_shape=sea.shape, dtype="uint8",
                     transform=from_origin(left, top, GRID_M, GRID_M)).astype(bool)
    area_km2 = float(sea.sum()) * GRID_M ** 2 / 1e6
    if area_km2 < MIN_SEA_KM2:
        return None

    rows, columns = np.flatnonzero(sea.any(axis=1)), np.flatnonzero(sea.any(axis=0))
    return Extent(
        bounds=(left + columns[0] * GRID_M - MARGIN_M, top - (rows[-1] + 1) * GRID_M - MARGIN_M,
                left + (columns[-1] + 1) * GRID_M + MARGIN_M, top - rows[0] * GRID_M + MARGIN_M),
        area_km2=round(area_km2, 1))
