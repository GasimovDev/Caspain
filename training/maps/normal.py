"""
Works out what is normal for each place and month, from the maps that history.py fetched.

    python maps/normal.py <folder>  [<first year> <last year>]  [<target>]

For each month it takes the maps from two weeks before to two weeks after it, of all years, and
writes the middle value and the spread of chlorophyll and mud. The spread is measured above the
middle value (84th percentile), because high values are what we look for. Four layers a month:
chlorophyll, its spread, mud, its spread, all as (log10 + 4) * 5000. 0 means that it is not known.
"""

from __future__ import annotations

import sys
import warnings
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import rasterio
from rasterio.transform import from_origin
from scipy import ndimage

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2] / "KazakhAI_ML_Gemini"))
from src.area.area import CRS  # noqa: E402
from src.detection.colour_map import believable  # noqa: E402
from src.images.ocean_colour import NORMAL_STEP_M, DayMap, map_bounds  # noqa: E402

TARGET = HERE.parents[2] / "KazakhAI_ML_Gemini/src/detection/normal_maps.tif"
LEAST_DAYS = 5              # with a value, to know what is normal
BLUR = 3                    # pixels: normal does not jump from one pixel to the next


def belongs(day: date, month: int) -> bool:
    """Within the month, or two weeks before or after it."""
    middle = date(day.year, month, 15)
    return min(abs((day - middle).days), 365 - abs((day - middle).days)) <= 29


def _clean(file: Path, day: date) -> Dict[str, np.ndarray]:
    """A map without the values that do not fit the light."""
    stored = np.load(file)
    found = DayMap(day, None, stored["chlorophyll"], stored["mud"], stored["light"].astype(np.float32), map_bounds(), NORMAL_STEP_M, 0)
    good = believable(found)
    return {name: np.where(good, stored[name], np.nan) for name in ("chlorophyll", "mud")}


def layers_of(values: np.ndarray) -> List[np.ndarray]:
    """Middle value and spread of maps on top of each other."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)             # places that no map saw
        middle, high = np.nanpercentile(values, [50, 84], axis=0)
    known = np.isfinite(values).sum(axis=0) >= LEAST_DAYS
    result = []
    for layer in (middle, np.maximum(high - middle, 0.02)):
        weight = ndimage.uniform_filter(known.astype(float), BLUR)
        blurred = ndimage.uniform_filter(np.where(known, layer, 0), BLUR) / np.maximum(weight, 1e-6)
        result.append(np.where(known, blurred, np.nan))
    return result


def main(folder: Path, years: Optional[List[int]] = None, target: Path = TARGET) -> None:
    files = {date.fromisoformat(file.stem): file for file in sorted(folder.glob("*.npz"))}
    if years:
        files = {day: file for day, file in files.items() if years[0] <= day.year <= years[1]}
    maps = {day: _clean(file, day) for day, file in files.items()}
    names = ("chlorophyll", "mud")
    layers = []
    for month in range(1, 13):
        days = [day for day in maps if belongs(day, month)]
        for name in names:
            layers += layers_of(np.stack([maps[day][name] for day in days]))
        print(month, len(days), "maps,", f"{np.isfinite(layers[-1]).mean():.0%} known", flush=True)
    stored = np.stack([np.where(np.isfinite(layer), np.clip(np.round((np.nan_to_num(layer) + 4) * 5000), 1, 65535), 0)
                       for layer in layers]).astype("uint16")
    left, _, _, top = map_bounds()
    with rasterio.open(target, "w", driver="GTiff", count=48, dtype="uint16", height=stored.shape[1], width=stored.shape[2],
                       crs=CRS, transform=from_origin(left, top, NORMAL_STEP_M, NORMAL_STEP_M), nodata=0,
                       compress="deflate", predictor=2) as file:
        file.update_tags(ENCODING="log10 = value / 5000 - 4, 0 = not known", YEARS=f"{min(files)} to {max(files)}, every third day",
                         LAYERS="for each month: chlorophyll mg/m3, its spread, mud g/m3, its spread",
                         CREDIT="Contains modified Copernicus Sentinel data 2025 and 2026")
        file.write(stored)
    print(target, target.stat().st_size // 1000, "KB")


if __name__ == "__main__":
    given = sys.argv[2:]
    main(Path(sys.argv[1]), [int(year) for year in given[:2]] or None, *(Path(name) for name in given[2:]))
