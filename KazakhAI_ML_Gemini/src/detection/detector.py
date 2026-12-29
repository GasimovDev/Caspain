"""
Finds dark patches in a radar image that could be oil, with fixed rules and no training.

Oil smooths the small waves, so less radar comes back and the place looks dark. Calm water,
ice and dry shore look dark too, so sea where nobody can judge is left out and counted. What
remains is a possible slick. Only a person can say that it is oil.

How the numbers below were chosen, and how often the patches are wrong on real images, is in
docs/superpowers/plans/2026-12-28-step-3-first-detector.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from affine import Affine
from rasterio.features import shapes
from scipy import ndimage

from src.area.area import GRID_M

DETECTOR = "dark-patch-3"      # change it with any number below, results keep this name

STEP_M = 2 * GRID_M            # the image is halved to 80 m, which takes out much of the grain
KM2 = (STEP_M / 1000) ** 2     # of one point
SMOOTH = 3                     # points, 240 m
NEIGHBOURHOOD = 151            # points, 12 km, to find out how bright the sea is around a point
ROUNDS = 3                     # of that search, each without the patches of the one before
NORMAL_DB = (-4.0, 2.0)        # sea between 4 dB brighter and 2 dB darker than its surroundings is normal
EDGE_DB, CORE_DB = 1.5, 3.0    # how much darker a patch is at its edge, and at least somewhere inside
MEAN_DB = 2.5                  # and on average. Weather fronts and waves below the surface stay under it
SMALLEST_KM2, LARGEST_KM2 = 1.0, 300.0
WIDEST_KM = 6.0
ICE_SHARE = 0.15
WIND_MS = (2.0, 12.0)
CALM_DB = -26.0                # on Sentinel-1, surroundings darker than this have no waves that oil could smooth
NORMAL_SHARE = 0.50            # less normal sea than this around a point means calm water. A slick of WIDEST_KM fills half
AROUND = 90                    # points, 7 km
DARK_AROUND = 0.10             # more dark sea than this around a patch means calm water
LAND_DB = 3.0                  # dry land that the sea mask does not know is this much brighter than the sea
LAND_KM2 = 1.0                 # and at least this large. A ship or a platform stays below 0.4
BESIDE = 6                     # points, 480 m, between a patch and such land


@dataclass(frozen=True)
class Patch:
    outline: Dict[str, Any]    # GeoJSON MultiPolygon in the metres of the image
    centre: Tuple[float, float]
    area_km2: float
    length_km: float
    contrast_db: float         # how much darker than its surroundings, on average
    wind_ms: float
    score: int                 # 0 to 100. It sorts patches and is not a chance of being oil


@dataclass(frozen=True)
class Detection:
    patches: List[Patch]       # the highest score first
    checkable_share: float     # of the sea in the image, 0 to 1
    left_out: Dict[str, float] # the rest of it, by reason
    wind_low_ms: float
    wind_high_ms: float


def was_tested_on(platform: str) -> bool:
    """Whether the numbers above were chosen and counted on images of this satellite."""
    return re.fullmatch("sentinel-1[a-z]", platform) is not None


def find_patches(brightness: np.ndarray, sea: np.ndarray, near_shore: np.ndarray, wind_ms: np.ndarray,
                 ice_share: np.ndarray, transform: Affine, calm_db: Optional[float] = CALM_DB,
                 chance: Optional[np.ndarray] = None, chance_from: float = 0.5) -> Detection:
    """Looks through one image.

    `brightness` and `sea` come from `brightness_of`. The other three are on the same grid of 80 m,
    and `transform` is the place of the 40 m grid of the image, which starts at the same corner.
    Sea darker than `calm_db` is calm water. With None only the share of normal sea decides about that.
    `chance` is what a trained network says about each point, from 0 to 1. Then the patches are the places
    with at least `chance_from`, and the rules only say where nobody can judge.
    """
    if not sea.any():
        return Detection([], 0.0, {reason: 0.0 for reason in ("shore", "ice", "wind", "calm_water")}, 0.0, 0.0)
    darkness, surroundings, normal = _compare_with_surroundings(brightness, sea)

    calm = normal < NORMAL_SHARE
    if calm_db is not None:
        calm |= surroundings < calm_db
    del surroundings, normal
    shore, ice = near_shore, ice_share >= ICE_SHARE
    wind = (wind_ms < WIND_MS[0]) | (wind_ms > WIND_MS[1])
    usable = sea & ~shore & ~ice & ~wind & ~calm

    dark = darkness > EDGE_DB if chance is None else sea & (chance >= chance_from)
    patches, among_calm, beside_land = _outline(darkness, dark, chance, sea, usable, wind_ms, transform)
    calm |= among_calm
    shore = shore | beside_land

    left_out, rest, total = {}, sea.copy(), sea.sum()
    for reason, where in (("shore", shore), ("ice", ice), ("wind", wind), ("calm_water", calm)):
        left_out[reason] = float((rest & where).sum() / total)
        rest &= ~where
    return Detection(patches=sorted(patches, key=lambda patch: -patch.score),
                     checkable_share=float(rest.sum() / total), left_out=left_out,
                     wind_low_ms=float(wind_ms[sea].min()), wind_high_ms=float(wind_ms[sea].max()))


def brightness_of(vv: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """The brightness in dB on the 80 m grid, with less grain, and where there is sea with data.

    `vv` holds the stored levels on the 40 m grid: 0 is no data, 1 is the darkest. An odd last
    row or column is not looked at.
    """
    power, sea = halve(vv)
    some = 1e-6
    brightness = _mean(power, SMOOTH) / np.maximum(_mean(sea.astype(np.float32), SMOOTH), some)
    return np.where(sea, 10 * np.log10(np.maximum(brightness, some)), 0).astype(np.float32), sea


def halve(vv: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """The mean power of 2 by 2 pixels, and where there is sea with data."""
    height, width = vv.shape[0] // 2, vv.shape[1] // 2
    power_of = 10 ** ((np.arange(65536, dtype=np.float32) / 500 - 60) / 10)
    power_of[0] = 0
    power, count = np.zeros((height, width), np.float32), np.zeros((height, width), np.uint8)
    for down in (0, 1):
        for right in (0, 1):
            part = vv[down:2 * height:2, right:2 * width:2]
            power += power_of[part]
            count += part > 0
    sea = count >= 2
    return np.where(sea, power / np.maximum(count, 1), 0).astype(np.float32), sea


def _mean(values: np.ndarray, size: int) -> np.ndarray:
    return ndimage.uniform_filter(values, size, mode="constant")


def _compare_with_surroundings(brightness: np.ndarray, sea: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """How many dB darker each point is than the sea around it, how bright that sea is, and
    which share of it is normal sea."""
    some = 1e-6
    is_sea = sea.astype(np.float32)
    normal = is_sea
    for _ in range(ROUNDS):
        surroundings = _mean(brightness * normal, NEIGHBOURHOOD) / np.maximum(_mean(normal, NEIGHBOURHOOD), some)
        darker = surroundings - brightness
        normal = (sea & (darker > NORMAL_DB[0]) & (darker < NORMAL_DB[1])).astype(np.float32)
    share = _mean(normal, NEIGHBOURHOOD) / np.maximum(_mean(is_sea, NEIGHBOURHOOD), some)
    return np.where(sea, darker, 0), surroundings, share


def _outline(darkness: np.ndarray, dark: np.ndarray, chance: Optional[np.ndarray], sea: np.ndarray, usable: np.ndarray,
             wind_ms: np.ndarray, transform: Affine) -> Tuple[List[Patch], np.ndarray, np.ndarray]:
    """The patches, and where dark places were taken for calm water or for the shore of new land."""
    numbers, count = ndimage.label(dark, np.ones((3, 3)))
    calm, shore = np.zeros(sea.shape, bool), np.zeros(sea.shape, bool)
    if not count:
        return [], calm, shore
    # How many points each dark place has: all of them, the usable ones, the very dark ones.
    points, good, core = (np.bincount(numbers[where], minlength=count + 1)
                          for where in (dark, usable & dark, darkness > CORE_DB))
    area = points * KM2
    possible = (area >= SMALLEST_KM2) & ((core > 0) | (chance is not None))
    judged = 2 * good >= points
    calm |= (possible & ~judged)[numbers]       # not even the rest of such a place can be judged

    patches, places = [], ndimage.find_objects(numbers)
    for number in np.flatnonzero(possible & judged):
        place = places[number - 1]
        own = numbers[place] == number
        wide = tuple(slice(max(0, side.start - AROUND), side.stop + AROUND) for side in place)
        others = sea[wide] & (numbers[wide] != number)
        dark_around = float((dark[wide] & others).sum() / max(1, others.sum()))
        width_km = 2 * float(ndimage.distance_transform_edt(np.pad(own, 1)).max()) * STEP_M / 1000
        if chance is None and (area[number] > LARGEST_KM2 or width_km > WIDEST_KM or dark_around > DARK_AROUND):
            calm[place] |= own
            continue
        if _land_beside(numbers[wide] == number, sea[wide] & (darkness[wide] < -LAND_DB)):
            shore[place] |= own
            continue
        contrast = float(darkness[place][own].mean())
        if chance is None and contrast < MEAN_DB:
            continue

        length_km = float(np.hypot(*own.shape)) * STEP_M / 1000
        wind = float(wind_ms[place][own].mean())
        score = (_score(contrast, dark_around, length_km / width_km, wind, float(area[number])) if chance is None
                 else round(100 * float(chance[place][own].mean())))
        corner = transform @ Affine.translation(2 * place[1].start, 2 * place[0].start) @ Affine.scale(2)
        rows, columns = np.nonzero(own)
        patches.append(Patch(
            outline=_polygons(own, corner), centre=corner @ (columns.mean() + 0.5, rows.mean() + 0.5),
            area_km2=float(area[number]), length_km=length_km, contrast_db=contrast, wind_ms=wind, score=score))
    return patches, calm, shore


def _land_beside(own: np.ndarray, bright: np.ndarray) -> bool:
    """The Caspian falls, so there are islands and strips of land that the sea mask of 2021 shows as sea."""
    numbers, count = ndimage.label(bright, np.ones((3, 3)))
    if not count:
        return False
    close = numbers[ndimage.distance_transform_edt(~own) <= BESIDE]
    area = np.bincount(numbers.ravel()) * KM2
    return bool((area[close[close > 0]] >= LAND_KM2).any())


def _polygons(own: np.ndarray, transform: Affine) -> Dict[str, Any]:
    found = shapes(own.astype(np.uint8), mask=own, connectivity=4, transform=transform)
    return {"type": "MultiPolygon", "coordinates": [shape["coordinates"] for shape, _ in found]}


def _score(contrast_db: float, dark_around: float, length_to_width: float, wind_ms: float, area_km2: float) -> int:
    """Five things that make a patch look like a slick, each from 0 to 1 and all with the same weight."""
    parts = ((contrast_db - EDGE_DB) / 2.5,
             1 - dark_around / DARK_AROUND,
             (length_to_width - 1) / 9,
             min((wind_ms - WIND_MS[0]) / 2, (WIND_MS[1] - wind_ms) / 4),
             np.log10(area_km2) / 1.5)
    return round(100 * float(np.mean(np.clip(parts, 0, 1))))
