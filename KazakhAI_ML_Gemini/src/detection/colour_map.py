"""
Finds places in a daily map with far more chlorophyll or mud than is normal there in that month.

No training is needed, because both are measured. What is normal comes from `normal_maps.tif`,
made by training/maps/normal.py from the maps of 2025 and 2026. The numbers below were chosen on
2025 and 2026 and tested on 2024, see docs/superpowers/plans/2026-12-29-pollution-ai.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.features import shapes
from rasterio.windows import from_bounds
from scipy import ndimage

from src.area.area import FOLDER as AREA_FOLDER, Bounds
from src.images.ocean_colour import STEP_M, DayMap, map_bounds

DETECTOR = "colour-map-2"           # change it with any number below, results keep this name

CLOUD_MARGIN = 3                    # pixels of 500 m around everything that was not seen
SHORE_MARGIN_M = 1000               # the bottom and the land shine through there
SPREADS = 3.0                       # so many times the usual spread above normal
LEAST_TIMES = 3.0                   # and at least so many times the normal value
LEAST = {"algae": 10.0, "muddy_water": 10.0}    # and at least so much: mg/m3 of chlorophyll, g/m3 of mud
SMALLEST_KM2 = {"algae": 20.0, "muddy_water": 50.0}
CLEAR_WATER = 5.0                   # g/m3 of mud. Where more is normal, wind stirs up mud on many days: no find
AROUND_M = 7500                     # so far around a find
LEAST_AROUND = 0.9                  # the map must have seen this share of the sea. Otherwise it may be cloud
# The light must fit the values. In two years of maps, clouds and haze that were taken for water did not:
BRIGHTEST_WATER = 0.04              # at 865 nm. Even the muddiest water stays under it, clouds do not
LEAST_RED = 0.008                   # at 665 nm, for 10 g/m3 of mud or more
LEAST_PEAK = 0.002                  # at 709 nm above its neighbours, for 10 mg/m3 of chlorophyll or more
# The colour must fit the kind: light at 709 nm compared with red. On 32 days with finds that were compared with
# photos, mud had 0.5 to 0.7, blooms 1.4 to 2.4, and clouds, haze and very thick mud 0.9 to 1.1.
LEAST_FOR_ALGAE = 1.2
MOST_FOR_MUD = 0.8

NORMAL_FILE = Path(__file__).resolve().parent / "normal_maps.tif"


@dataclass(frozen=True)
class Normal:
    """What is usual in one month: the middle value and the spread, as log10, on a coarser grid."""

    chlorophyll: np.ndarray
    chlorophyll_spread: np.ndarray
    mud: np.ndarray
    mud_spread: np.ndarray


@dataclass(frozen=True)
class Unusual:
    kind: str                       # algae or muddy_water
    outline: Dict[str, Any]         # GeoJSON MultiPolygon in metres
    centre: Tuple[float, float]
    area_km2: float
    length_km: float
    level: float                    # the middle value inside: mg/m3 of chlorophyll or g/m3 of mud
    times_normal: float


@dataclass(frozen=True)
class MapResult:
    finds: List[Unusual]            # the largest first
    seen_share: float               # of the sea away from the shore, 0 to 1
    no_normal: float                # and how much of it could not be judged because nobody knows what is normal there
    seen: np.ndarray                # where the map can be judged
    unusual: Dict[str, np.ndarray]  # and where algae or muddy water are unusual there, also in small places


def watched_sea() -> np.ndarray:
    """Where the pixels of a daily map lie wholly in watched sea and away from the shore."""
    return _watched()[0]


def near_shore() -> float:
    """The share of the watched sea that is not in `watched_sea()`."""
    return _watched()[1]


@lru_cache(maxsize=1)
def _watched() -> Tuple[np.ndarray, float]:
    bounds = map_bounds()
    shape = round((bounds[3] - bounds[1]) / STEP_M), round((bounds[2] - bounds[0]) / STEP_M)
    with rasterio.open(AREA_FOLDER / "sea_mask.tif") as file:
        # Reading whole at 100 m and then thinning keeps the memory small.
        fine = file.read(1, window=from_bounds(*bounds, transform=file.transform), boundless=True, fill_value=0,
                         out_shape=(shape[0] * 5, shape[1] * 5), resampling=Resampling.nearest) > 0
    margin, whole = round(SHORE_MARGIN_M / 100), int(fine.sum())
    fine = ndimage.uniform_filter(fine.astype(np.float32), 2 * margin + 1, mode="constant") > 0.999
    away = fine.reshape(shape[0], 5, shape[1], 5).all(axis=(1, 3))
    return away, 1 - 25 * int(away.sum()) / whole


def normal_of(month: int) -> Normal:
    with rasterio.open(NORMAL_FILE) as file:
        stored = file.read([4 * (month - 1) + layer for layer in (1, 2, 3, 4)])
    return Normal(*np.where(stored > 0, stored / np.float32(5000) - 4, np.nan).astype(np.float32))


def usually_clear(bounds: Bounds, step_m: float, month: int) -> np.ndarray:
    """Where the water is clear on most days of a month, on any grid. Where that is not known, it says no."""
    left, bottom, right, top = map_bounds()
    with np.errstate(invalid="ignore"):
        clear = np.pad(normal_of(month).mud <= np.log10(CLEAR_WATER), 1)        # the border stands for everything outside
    cell = (top - bottom) / (clear.shape[0] - 2)
    down = top - bounds[3] + step_m * (np.arange(round((bounds[3] - bounds[1]) / step_m)) + 0.5)
    across = bounds[0] - left + step_m * (np.arange(round((bounds[2] - bounds[0]) / step_m)) + 0.5)
    rows, columns = (np.clip(np.floor(along / cell).astype(int) + 1, 0, size - 1) for along, size in zip((down, across), clear.shape))
    return clear[np.ix_(rows, columns)]


def believable(found: DayMap) -> np.ndarray:
    """Where a map shows water, and values that fit the light it reflects."""
    red, edge, near, far = found.light
    with np.errstate(invalid="ignore"):         # not seen is NaN, and compares as False
        peak = edge - (red + (near - red) * (708.75 - 665) / (753.75 - 665))
        return ((far < BRIGHTEST_WATER) & np.isfinite(found.chlorophyll) & np.isfinite(found.mud)
                & ((found.mud < 1) | (red >= LEAST_RED)) & ((found.chlorophyll < 1) | (peak >= LEAST_PEAK)))


def find_unusual(found: DayMap, normal: Normal, sea: np.ndarray) -> MapResult:
    """Looks through one map. `sea` is `watched_sea()`, and `normal` belongs to the month of the map."""
    believed = believable(found)
    seen = ndimage.minimum_filter(believed, 2 * CLOUD_MARGIN + 1, mode="nearest")
    by = found.chlorophyll.shape[0] // normal.chlorophyll.shape[0]
    usual = {name: _finer(getattr(normal, name), by) for name in Normal.__dataclass_fields__}
    known = np.isfinite(usual["chlorophyll"]) & np.isfinite(usual["mud"])
    seen &= sea & known
    count = max(1, int(sea.sum()))

    above = {}
    for kind, name in (("algae", "chlorophyll"), ("muddy_water", "mud")):
        level = _smooth(getattr(found, name), seen)
        excess = level - usual[name]
        needed = np.maximum(SPREADS * usual[name + "_spread"], np.log10(LEAST_TIMES))
        above[kind] = np.where(seen & (excess >= needed) & (level >= np.log10(LEAST[kind])), excess / needed, 0), level, excess
    red, edge = found.light[:2]
    above["algae"][0][~(edge >= LEAST_FOR_ALGAE * red)] = 0
    above["muddy_water"][0][~(edge <= MOST_FOR_MUD * red)] = 0
    above["muddy_water"][0][~(usual["mud"] <= np.log10(CLEAR_WATER))] = 0
    # Where both are high, the one that stands out more gives the name.
    algae = above["algae"][0] > above["muddy_water"][0]
    mud = (above["muddy_water"][0] > 0) & ~algae
    place = Affine.translation(found.bounds[0], found.bounds[3]) @ Affine.scale(found.step_m, -found.step_m)
    finds = [find for kind, where in (("algae", algae), ("muddy_water", mud))
             for find in _outline(kind, where, *above[kind][1:], believed, sea, place, found.step_m)]
    return MapResult(sorted(finds, key=lambda find: -find.area_km2), float(seen.sum() / count),
                     float((sea & ~known).sum() / count), seen, {"algae": algae, "muddy_water": mud})


def _finer(values: np.ndarray, by: int) -> np.ndarray:
    return values.repeat(by, axis=0).repeat(by, axis=1)


def _smooth(values: np.ndarray, seen: np.ndarray) -> np.ndarray:
    """The middle value of 3 by 3 pixels, so that single high ones do not count."""
    filled = np.where(np.isfinite(values), values, -4).astype(np.float32)
    return np.where(seen, ndimage.median_filter(filled, 3), np.nan)


def _outline(kind: str, where: np.ndarray, level: np.ndarray, excess: np.ndarray, seen: np.ndarray, sea: np.ndarray,
             place: Affine, step_m: int) -> List[Unusual]:
    where = ndimage.binary_opening(where, np.ones((3, 3)))              # threads of one or two pixels are noise
    numbers, count = ndimage.label(where, np.ones((3, 3)))
    if not count:
        return []
    km2 = (step_m / 1000) ** 2
    area = np.bincount(numbers.ravel()) * km2
    finds = []
    for number, box in enumerate(ndimage.find_objects(numbers), 1):
        if area[number] < SMALLEST_KM2[kind] or _seen_around(numbers, number, box, seen, sea, round(AROUND_M / step_m)) < LEAST_AROUND:
            continue
        own = numbers[box] == number
        corner = place @ Affine.translation(box[1].start, box[0].start)
        rows, columns = np.nonzero(own)
        outline = [shape["coordinates"] for shape, _ in shapes(own.astype(np.uint8), mask=own, connectivity=4, transform=corner)]
        finds.append(Unusual(
            kind, {"type": "MultiPolygon", "coordinates": outline}, corner @ (columns.mean() + 0.5, rows.mean() + 0.5),
            float(area[number]), float(np.hypot(*own.shape)) * step_m / 1000,
            float(10 ** np.median(level[box][own])), float(10 ** np.median(excess[box][own]))))
    return finds


def _seen_around(numbers: np.ndarray, number: int, box: Tuple[slice, slice], seen: np.ndarray, sea: np.ndarray, away: int) -> float:
    """The share of the watched sea within `away` pixels of a find that the map saw."""
    wider = tuple(slice(max(0, side.start - away), side.stop + away) for side in box)
    near = (ndimage.distance_transform_edt(numbers[wider] != number) <= away) & sea[wider]
    return float(seen[wider][near].mean())
