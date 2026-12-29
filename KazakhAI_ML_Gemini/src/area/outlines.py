"""Compares outlines on the map. All of them are GeoJSON polygons in longitude and latitude."""

from __future__ import annotations

from typing import Any, Dict

import numpy as np
from rasterio.features import bounds, rasterize
from rasterio.transform import from_origin
from rasterio.warp import transform_geom

from src.area.area import CRS

STEP_M = 250


def overlap(one: Dict[str, Any], other: Dict[str, Any], apart_m: float = 0) -> bool:
    """Whether two outlines touch, or lie at most about `apart_m` from each other."""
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
