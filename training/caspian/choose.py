"""
Chooses windows of colour photos of the Caspian and saves them for labelling and training.

    python caspian/choose.py <folder> [<place> ...]

For each place it goes through the passes of 2025 and 2026 in a fixed random order, one per month,
and keeps the first ones that show the sea without clouds. The public catalogue of Copernicus says
beforehand which passes cover the place and are mostly clear (no login needed). It never looks at what the photo shows,
so the choice does not favour spills. What was chosen is written to windows.csv in this folder.
"""

from __future__ import annotations

import csv
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.warp import transform

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "KazakhAI_ML_Gemini"))
from src.images.sentinel2 import (FILE_URL, Details, PhotoError, Scene, _layer, _names, find_photos,  # noqa: E402
                                  read_details, read_photo, scene_from)

HALF_M = 7000
STEP_M = 20
CLEAR_SHARE = 0.8
MOST_CLOUD = 40                                     # percent of the whole tile
CATALOGUE = "https://stac.dataspace.copernicus.eu/v1/search"
START, END = datetime(2025, 1, 1, tzinfo=timezone.utc), datetime(2026, 12, 29, tzinfo=timezone.utc)

# name: longitude, latitude, how many windows
PLACES: Dict[str, Tuple[float, float, int]] = {
    "oil-rocks": (50.85, 40.22, 14), "chilov": (50.62, 40.36, 6), "guneshli": (51.25, 40.20, 6),
    "baku-bay": (49.97, 40.25, 6), "route-south": (50.75, 41.40, 6), "route-north": (51.15, 42.30, 6),
    "aktau": (51.12, 43.60, 6), "bautino": (50.20, 44.68, 6), "kashagan": (51.60, 46.20, 6),
    "ural-mouth": (51.75, 46.72, 6), "volga-east": (49.30, 45.75, 6), "north-open": (50.40, 45.50, 5),
    "kalamkas": (51.30, 45.75, 5), "cheleken": (52.72, 39.55, 6), "kura-mouth": (49.50, 39.32, 5),
    "sefid-rud": (50.05, 37.55, 5)}


def tile_of(x: float, y: float) -> str:
    """The Sentinel-2 tile of a point in EPSG:32639, for the latitudes of the Caspian."""
    column, row = int(x // 100_000), int(y // 100_000)
    return f"39{'T' if row >= 44 else 'S'}{'STUVWXYZ'[column - 1]}{'ABCDEFGHJKLMNPQRSTUV'[row % 20]}"


def promising(lon: float, lat: float) -> Set[datetime]:
    """When a pass covered the whole window with few clouds in its tile."""
    away = 0.09                                     # degrees, a little more than half a window
    corners = [[lon - away, lat - away], [lon + away, lat - away], [lon + away, lat + away], [lon - away, lat + away]]
    asked = {"collections": ["sentinel-2-l1c"], "limit": 100, "datetime": f"{START:%Y-%m-%dT%H:%M:%SZ}/{END:%Y-%m-%dT%H:%M:%SZ}",
             "filter-lang": "cql2-json", "filter": {"op": "and", "args": [
                 {"op": "<", "args": [{"property": "eo:cloud_cover"}, MOST_CLOUD]},
                 {"op": "s_contains", "args": [{"property": "geometry"}, {"type": "Polygon", "coordinates": [corners + corners[:1]]}]}]},
             "fields": {"include": ["id"], "exclude": ["assets", "links", "geometry"]}}
    times: Set[datetime] = set()
    url: Optional[str] = CATALOGUE
    while url:
        answer = requests.post(url, json=asked, timeout=60)
        answer.raise_for_status()
        found = answer.json()
        times |= {scene.captured_at for scene in map(scene_from, (item["id"] for item in found["features"])) if scene}
        following = next((link for link in found.get("links", []) if link["rel"] == "next"), None)
        url = following and following["href"]
        asked = {**asked, **(following or {}).get("body", {})}
    return times


def looks_clear(scene: Scene, details: Details, bounds: Tuple[float, float, float, float]) -> bool:
    names = _names(requests.Session(), details.folder + "QI_DATA/")
    mask = next((name for name in names if name.endswith("MSK_CLASSI_B00.jp2")), None)
    if mask is None:
        return False
    path = "/vsicurl/" + FILE_URL + mask
    cloud = sum(_layer(path, bounds, 100, layer, Resampling.nearest) > 0 for layer in (1, 2))
    return bool((cloud == 0).mean() >= CLEAR_SHARE)


def choose(name: str, folder: Path) -> List[Dict[str, object]]:
    lon, lat, wanted = PLACES[name]
    (x,), (y,) = transform("EPSG:4326", "EPSG:32639", [lon], [lat])
    x, y = round(x / 100) * 100, round(y / 100) * 100
    bounds = (x - HALF_M, y - HALF_M, x + HALF_M, y + HALF_M)
    good = promising(lon, lat)
    scenes = [scene for scene in find_photos(tile_of(x, y), START, END) if scene.captured_at in good]
    print(name, tile_of(x, y), len(scenes), "passes", flush=True)
    random.Random(name).shuffle(scenes)
    rows: List[Dict[str, object]] = []
    months: Dict[Tuple[int, int], int] = {}
    each = -(-wanted // 12)                    # a second photo of a month only if twelve months are not enough
    for scene in scenes:
        month = (0, scene.captured_at.month)
        if months.get(month, 0) >= each:
            continue
        try:
            details = read_details(scene)
            if not looks_clear(scene, details, bounds):
                continue
            target = folder / f"{name}_{scene.captured_at:%Y%m%d}.npz"
            if not target.exists():                             # otherwise an earlier run has it
                photo = read_photo(scene, details, bounds, None, STEP_M)
                bands = photo.bands()
                if np.isfinite(bands[1]).mean() < 0.99:
                    continue
                np.savez(target, bands=bands.astype(np.float16), clear=photo.clear)
        except (PhotoError, rasterio.errors.RasterioError) as exc:
            print(name, scene.photo_id, "left out:", exc, flush=True)
            continue
        rows.append({"window": target.stem, "place": name, "photo": scene.photo_id, "left": bounds[0], "top": bounds[3],
                     "sun_zenith": round(details.sun_zenith, 1), "glare_angle": round(details.glare_angle, 1),
                     "clear": round(float(np.load(target)["clear"].mean()), 2)})
        months[month] = months.get(month, 0) + 1
        print(target.stem, "glare", rows[-1]["glare_angle"], flush=True)
        if len(rows) == wanted:
            break
    return rows


def main(folder: Path, places: List[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    os.environ.update(GDAL_HTTP_TIMEOUT="60", GDAL_HTTP_CONNECTTIMEOUT="10", GDAL_HTTP_MAX_RETRY="3", GDAL_HTTP_RETRY_DELAY="3")
    with ThreadPoolExecutor(8) as pool:
        rows = [row for found in pool.map(lambda name: choose(name, folder), places or PLACES) for row in found]
    if places and (HERE / "windows.csv").exists():
        with (HERE / "windows.csv").open(encoding="utf-8") as file:
            rows += [row for row in csv.DictReader(file) if row["place"] not in places]
    with (HERE / "windows.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(rows[0]))
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda row: str(row["window"])))
    print(len(rows), "windows")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
