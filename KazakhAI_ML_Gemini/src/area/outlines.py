"""Compares outlines on the map with each other, and finds their pixels in an image. All of them are GeoJSON."""

from __future__ import annotations

from math import ceil, floor
from typing import Any, Dict, Tuple

import numpy as np
from affine import Affine
from rasterio import DatasetReader
from rasterio.features import bounds, rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform_geom
from rasterio.windows import Window, from_bounds

from src.area.area import CRS

STEP_M = 250


def overlap(one: Dict[str, Any], other: Dict[str, Any], apart_m: float = 0) -> bool:
    """Whether two outlines in longitude and latitude touch, or lie at most about `apart_m` from each other."""
    shapes = [transform_geom("EPSG:4326", CRS, shape) for shape in (one, other)]
    boxes = np.array([bounds(shape) for shape in shapes])
    left, bottom = boxes[:, :2].max(axis=0) - apart_m - STEP_M
    right, top = boxes[:, 2:].min(axis=0) + apart_m + STEP_M
    if left >= right or bottom >= top:
        return False
    # Only the part where both can be has to be compared.
    size = int(np.ceil((top - bottom) / STEP_M)), int(np.ceil((right - left) / STEP_M))
    place = from_origin(left, top, STEP_M, STEP_M)
    first, second = (rasterize([shape], out_shape=size, transform=place, all_touched=True).astype(bool) for shape in shapes)
    if not first.any() or not second.any():
        return False
    if apart_m > STEP_M:
        from scipy import ndimage
        return bool((ndimage.distance_transform_edt(~first)[second] * STEP_M <= apart_m).any())
    return bool((first & second).any())


def inside(file: DatasetReader, shape: Dict[str, Any]) -> Tuple[np.ndarray, Window]:
    """The pixels of a map that lie in an outline in metres, and the window of the map that they are in.

    At least one pixel, also if the outline is smaller than that. The window may lie outside of the map.
    """
    window = from_bounds(*bounds(shape), file.transform)
    left, top = floor(window.col_off + 1e-6), floor(window.row_off + 1e-6)
    size = (max(1, ceil(window.row_off + window.height - 1e-6) - top), max(1, ceil(window.col_off + window.width - 1e-6) - left))
    place = file.transform @ Affine.translation(left, top)
    pixels = rasterize([shape], out_shape=size, transform=place).astype(bool)
    if not pixels.any():
        pixels = rasterize([shape], out_shape=size, transform=place, all_touched=True).astype(bool)
    return pixels, Window(left, top, size[1], size[0])
