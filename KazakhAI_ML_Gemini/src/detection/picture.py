"""
Draws one find, so that a person can judge it.

The same piece of the radar image or photo is shown twice: plain on the left, and on the right with the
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
from rasterio.transform import from_origin
from rasterio.warp import transform_geom
from rasterio.windows import from_bounds
from rasterio.windows import transform as window_transform
from scipy import ndimage

from src.area.area import CRS, Bounds
from src.detection.detector import SMOOTH, STEP_M, halve
from src.images.sentinel2 import Photo

MARGIN = 1.3                            # the picture is this much wider than the patch
LEAST_M, MOST_M = 40_000, 120_000       # but within these limits
LEAST_PHOTO_M = 12_000                  # photos show more detail
LEAST_MAP_M = 100_000                   # daily maps show less
MAP_COLOURS = ((25, 30, 90), (25, 130, 140), (240, 230, 90))     # for 1, 10 and 100 mg/m3 or g/m3
LEAST_RANGE = 0.01                      # of reflectance, between black and white
MOST_POINTS = 600                       # on each side
DARKER_DB, BRIGHTER_DB = 8.0, 5.0       # black and white, compared with the sea in the picture
NO_DATA, RED, BLUE, YELLOW, WHITE = (60, 60, 60), (255, 40, 40), (80, 160, 255), (255, 220, 0), (255, 255, 255)
BAR_M, BAR_POINTS, GAP_POINTS = 10_000, 4, 6

Colour = Tuple[int, int, int]


def draw(file: DatasetReader, outline: Dict[str, Any], others: Sequence[Dict[str, Any]]) -> bytes:
    """A PNG of the patch with this outline. Outlines are GeoJSON in longitude and latitude."""
    shape = transform_geom("EPSG:4326", CRS, outline)
    left, bottom, right, top = bounds(shape)
    half = _half_side((left, bottom, right, top), LEAST_M)
    x, y = (left + right) / 2, (bottom + top) / 2
    window = from_bounds(x - half, y - half, x + half, y + half, file.transform).round_offsets().round_lengths()
    power, sea = halve(file.read(1, window=window, boundless=True, fill_value=0))
    by = int(np.ceil(max(power.shape) / MOST_POINTS))
    grey = _grey(*_coarser(power, sea, by))

    place = window_transform(window, file.transform) @ Affine.scale(2 * by)
    plain = np.stack([np.where(grey < 0, shade, grey) for shade in NO_DATA]).astype(np.uint8)
    return _twice(plain, [shape], [transform_geom("EPSG:4326", CRS, other) for other in others], place, STEP_M * by)


def draw_photo(photo: Photo, outline: Dict[str, Any], others: Sequence[Dict[str, Any]]) -> bytes:
    """The same for a colour photo. Its colours are stretched, so that films and stripes can be seen."""
    shape = transform_geom("EPSG:4326", CRS, outline)
    half = _half_side(bounds(shape), LEAST_PHOTO_M)
    step, (left, _, _, top) = photo.step_m, photo.bounds
    height, width = photo.clear.shape
    x, y = (bounds(shape)[0] + bounds(shape)[2]) / 2, (bounds(shape)[1] + bounds(shape)[3]) / 2
    rows, columns = _inside((top - y - half) / step, 2 * half / step, height), _inside((x - half - left) / step, 2 * half / step, width)
    by = int(np.ceil(max(rows.stop - rows.start, columns.stop - columns.start) / MOST_POINTS))
    rows, columns = slice(rows.start, rows.stop, by), slice(columns.start, columns.stop, by)
    light, clear = photo.bands(rows, columns)[[3, 2, 1]], photo.clear[rows, columns]
    known = np.isfinite(light).all(axis=0)
    plain = np.empty(light.shape, np.uint8)
    for colour, values, shade in zip(plain, light, NO_DATA):
        usual = values[known & clear] if (known & clear).any() else values[known]
        low, high = np.percentile(usual, [0.5, 99.5]) if usual.size else (0, 1)
        colour[:] = np.where(known, np.clip((np.nan_to_num(values) - low) / max(high - low, LEAST_RANGE) * 235 + 10, 0, 255), shade)
    place = from_origin(left, top, step, step) @ Affine.translation(columns.start, rows.start) @ Affine.scale(by)
    return _twice(plain, [shape], [transform_geom("EPSG:4326", CRS, other) for other in others], place, step * by)


def _inside(first: float, count: float, whole: int) -> slice:
    """So many pixels of a photo. At its side they are moved inwards, so that the picture keeps its size."""
    count = min(round(count), whole)
    start = min(max(0, int(first)), whole - count)
    return slice(start, start + count)


def draw_values(values: np.ndarray, area: Bounds, shape: Dict[str, Any], others: Sequence[Dict[str, Any]]) -> bytes:
    """The same for the values of a daily map, given as log10. Here all outlines are in metres."""
    step = (area[2] - area[0]) / values.shape[1]
    half = _half_side(bounds(shape), LEAST_MAP_M)
    x, y = (bounds(shape)[0] + bounds(shape)[2]) / 2, (bounds(shape)[1] + bounds(shape)[3]) / 2
    first_row, first_column, side = round((area[3] - y - half) / step), round((x - half - area[0]) / step), round(2 * half / step)
    rows, columns = (np.arange(first, first + side) for first in (first_row, first_column))
    known = np.ix_((rows >= 0) & (rows < values.shape[0]), (columns >= 0) & (columns < values.shape[1]))
    piece = np.full((side, side), np.nan, np.float32)
    piece[known] = values[np.ix_(rows[known[0].ravel()], columns[known[1].ravel()])]
    larger = max(1, MOST_POINTS // side)
    piece = piece.repeat(larger, axis=0).repeat(larger, axis=1)
    plain = np.stack([np.where(np.isfinite(piece), np.interp(np.nan_to_num(piece), (0, 1, 2), shades), shade)
                      for shades, shade in zip(zip(*MAP_COLOURS), NO_DATA)]).astype(np.uint8)
    place = from_origin(area[0], area[3], step, step) @ Affine.translation(first_column, first_row) @ Affine.scale(1 / larger)
    return _twice(plain, [shape], list(others), place, step / larger)


def _half_side(box: Tuple[float, float, float, float], least: float) -> float:
    return min(max(MARGIN * max(box[2] - box[0], box[3] - box[1]), least), MOST_M) / 2


def _twice(plain: np.ndarray, own: List[Dict[str, Any]], others: List[Dict[str, Any]], place: Affine, metres: float) -> bytes:
    """The picture without and with the outlines, next to each other."""
    size = plain.shape[1:]
    outlined = plain.copy()
    _paint(outlined, rim(others, size, place), BLUE)
    _paint(outlined, rim(own, size, place), RED)
    bar = np.zeros(size, bool)
    bar[-16:-16 + BAR_POINTS, 12:12 + round(BAR_M / metres)] = True
    for half_picture in (plain, outlined):
        _paint(half_picture, bar, YELLOW)
    gap = np.full((3, size[0], GAP_POINTS), np.array(WHITE)[:, None, None], np.uint8)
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
