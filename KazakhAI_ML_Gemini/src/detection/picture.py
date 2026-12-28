"""
Draws one possible slick, so that a person can judge it.

The same piece of the radar image is shown twice: plain on the left, and on the right with the
outline in red and the other possible slicks of the image in blue. The yellow bar is 10 km long.
"""

from __future__ import annotations

import warnings
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np
from affine import Affine
from rasterio import DatasetReader
from rasterio.errors import NotGeoreferencedWarning
from rasterio.features import bounds, rasterize
from rasterio.io import MemoryFile
from rasterio.warp import transform_geom
from rasterio.windows import from_bounds
from rasterio.windows import transform as window_transform
from scipy import ndimage

from src.area.area import CRS
from src.detection.detector import SMOOTH, STEP_M, halve

MARGIN = 1.3                            # the picture is this much wider than the patch
LEAST_M, MOST_M = 40_000, 120_000       # but within these limits
MOST_POINTS = 600                       # on each side
DARKER_DB, BRIGHTER_DB = 8.0, 5.0       # black and white, compared with the sea in the picture
NO_DATA, RED, BLUE, YELLOW, WHITE = (60, 60, 60), (255, 40, 40), (80, 160, 255), (255, 220, 0), (255, 255, 255)
BAR_M, BAR_POINTS, GAP_POINTS = 10_000, 4, 6

Colour = Tuple[int, int, int]


def draw(file: DatasetReader, outline: Dict[str, Any], others: Sequence[Dict[str, Any]]) -> bytes:
    """A PNG of the patch with this outline. Outlines are GeoJSON in longitude and latitude."""
    shape = transform_geom("EPSG:4326", CRS, outline)
    left, bottom, right, top = bounds(shape)
    half = min(max(MARGIN * max(right - left, top - bottom), LEAST_M), MOST_M) / 2
    x, y = (left + right) / 2, (bottom + top) / 2
    window = from_bounds(x - half, y - half, x + half, y + half, file.transform).round_offsets().round_lengths()
    power, sea = halve(file.read(1, window=window, boundless=True, fill_value=0))
    by = int(np.ceil(max(power.shape) / MOST_POINTS))
    grey = _grey(*_coarser(power, sea, by))

    place = window_transform(window, file.transform) @ Affine.scale(2 * by)
    plain = np.stack([np.where(grey < 0, shade, grey) for shade in NO_DATA]).astype(np.uint8)
    outlined = plain.copy()
    _paint(outlined, rim([transform_geom("EPSG:4326", CRS, other) for other in others], grey.shape, place), BLUE)
    _paint(outlined, rim([shape], grey.shape, place), RED)
    bar = np.zeros(grey.shape, bool)
    bar[-16:-16 + BAR_POINTS, 12:12 + round(BAR_M / (STEP_M * by))] = True
    for half_picture in (plain, outlined):
        _paint(half_picture, bar, YELLOW)
    gap = np.full((3, grey.shape[0], GAP_POINTS), np.array(WHITE)[:, None, None], np.uint8)
    return _png(np.concatenate([plain, gap, outlined], axis=2))


def _coarser(power: np.ndarray, sea: np.ndarray, by: int) -> Tuple[np.ndarray, np.ndarray]:
    """Sums of power and of points with data, over squares of `by` points. The rest at the edge is cut."""
    rows, columns = power.shape[0] // by, power.shape[1] // by
    return tuple(values[:rows * by, :columns * by].astype(np.float32).reshape(rows, by, columns, by).sum((1, 3))
                 for values in (power, sea))


def _grey(power: np.ndarray, count: np.ndarray) -> np.ndarray:
    """0 to 255 around the usual brightness of this piece of sea, and -1 without data."""
    known = count > 0
    if not known.any():
        return np.full(power.shape, -1)
    smooth = ndimage.uniform_filter(power, SMOOTH) / np.maximum(ndimage.uniform_filter(count, SMOOTH), 1e-6)
    brightness = 10 * np.log10(np.maximum(smooth, 1e-9))
    darkest = np.median(brightness[known]) - DARKER_DB
    grey = np.clip((brightness - darkest) / (DARKER_DB + BRIGHTER_DB) * 255, 0, 255)
    return np.where(known, grey, -1).astype(np.int16)


def rim(shapes: List[Dict[str, Any]], size: Tuple[int, int], place: Affine) -> np.ndarray:
    """The outer rim of the outlines, so that the patch itself stays visible."""
    if not shapes:
        return np.zeros(size, bool)
    inside = rasterize(shapes, out_shape=size, transform=place).astype(bool)
    return ndimage.binary_dilation(inside, iterations=2) & ~ndimage.binary_dilation(inside)


def _paint(colours: np.ndarray, where: np.ndarray, colour: Colour) -> None:
    for channel, value in zip(colours, colour):
        channel[where] = value


def _png(colours: np.ndarray) -> bytes:
    with warnings.catch_warnings(), MemoryFile() as memory:
        warnings.simplefilter("ignore", NotGeoreferencedWarning)  # a picture has no place on the map
        with memory.open(driver="PNG", height=colours.shape[1], width=colours.shape[2], count=3, dtype="uint8") as out:
            out.write(colours)
        return bytes(memory.read())
