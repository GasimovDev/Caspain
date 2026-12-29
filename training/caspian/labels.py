"""
Makes the labels of the Caspian windows that choose.py fetched.

    python caspian/labels.py <folder with the windows> <network that suggests the outline of films>

Each window gets a small picture in `masks/` that gives a kind to each pixel, or 255 for "not known":

- Clean and muddy water are told apart by a rule: mud makes water reflect more red light than near-infrared.
- Clouds are brighter than the sea in short-wave infrared. Only windows that show clouds are searched for them.
- Films are drawn by hand: a rough outline from looking at the window at full size, and inside of it what an
  earlier network suggests. Whatever else lies inside of it stays unknown.
- What two people could see differently (calm water in the glitter of the sun, land, shallow water with plants)
  stays unknown.

`labels.csv` has one row per window: what it shows in my opinion, and whether it belongs to the lists for
learning or for the exam. Whole places are kept for the exam, chosen before any training. Only Oil Rocks is in both
lists, with different days, because films were found nowhere else.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

import numpy as np
import rasterio
from rasterio.features import rasterize
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "photos"))

WATER, OIL, ALGAE, MUD, FLOATING, SOLID, CLOUD, UNKNOWN = 0, 1, 2, 3, 4, 5, 6, 255
RED, EDGE, GREEN, NARROW_NIR, SWIR = 3, 4, 2, 8, 9
SEEN_AS_MUD, SEEN_AS_CLEAR = 0.020, 0.012           # red minus near-infrared
PLANTS = 1.15                                       # light at 705 nm compared with red
Outline = List[Tuple[int, int]]                     # column and row in the window


class Recipe(NamedTuple):
    shows: str                          # film, clean, mud, cloud or unclear
    clouds: bool = False
    films: Tuple[Outline, ...] = ()
    unknown: Tuple[Outline, ...] = ()
    note: str = ""


ALL: Outline = [(0, 0), (700, 0), (700, 700), (0, 700)]
RECIPES: Dict[str, Recipe] = {
    "oil-rocks_20250426": Recipe(
        "film", films=([(0, 90), (90, 40), (215, 25), (240, 0), (290, 0), (370, 130), (250, 120), (240, 300), (300, 380), (120, 330), (0, 240)],
                       [(290, 300), (380, 220), (640, 180), (700, 330), (700, 640), (640, 690), (520, 640), (480, 600), (300, 540)],
                       [(560, 0), (600, 0), (700, 190), (700, 290), (590, 130)]),
        unknown=([(380, 235), (620, 220), (620, 380), (500, 380), (470, 490), (330, 520), (230, 520), (230, 480), (330, 430)],),
        note="wide films to both sides of the platforms, some thin cloud over them"),
    "oil-rocks_20250516": Recipe(
        "film", clouds=True, films=([(315, 280), (345, 285), (440, 380), (420, 410), (390, 405), (325, 330)],),
        unknown=([(380, 200), (450, 210), (520, 380), (440, 400), (380, 330)], [(0, 40), (250, 110), (250, 160), (0, 90)])),
    "oil-rocks_20250625": Recipe(
        "film", films=([(0, 0), (480, 0), (480, 90), (700, 110), (700, 660), (600, 610), (350, 440), (250, 320), (250, 130), (170, 135), (0, 90)],)),
    "oil-rocks_20250804": Recipe(
        "film", films=([(0, 0), (260, 0), (330, 120), (500, 220), (580, 250), (540, 380), (420, 340), (240, 310), (150, 130), (0, 90)],)),
    "oil-rocks_20250807": Recipe(
        "film", films=([(0, 0), (500, 0), (500, 110), (400, 170), (480, 230), (620, 420), (700, 440), (700, 680), (420, 640), (240, 470), (190, 200), (130, 130), (0, 90)],)),
    "oil-rocks_20260312": Recipe(
        "film", films=([(230, 30), (330, 30), (420, 220), (700, 340), (700, 490), (580, 510), (330, 300), (250, 150)],),
        unknown=([(600, 90), (700, 40), (700, 380), (620, 350)], [(640, 510), (700, 480), (700, 660), (640, 640)]), note="thin films, weak light"),
    "oil-rocks_20260618": Recipe("unclear", unknown=(ALL,), note="patches of calm water in the glitter of the sun, cut by a detector seam"),
    "chilov_20260608": Recipe("unclear", unknown=([(0, 0), (480, 0), (480, 480), (200, 480), (0, 160)],), note="as on oil-rocks_20260618"),
    "chilov_20250715": Recipe("unclear", unknown=(ALL,), note="almost no wind, bright and dark water everywhere"),
    "guneshli_20260526": Recipe("clean", unknown=([(0, 90), (200, 0), (200, 560), (0, 560)],), note="calm dark lines at the left edge"),
    "route-north_20260618": Recipe("clean", note="calm lines of the currents all over"),
    "sefid-rud_20260608": Recipe("clean", unknown=([(450, 0), (700, 0), (700, 700), (300, 700)],), note="calm lines of the currents all over"),
    "route-south_20260623": Recipe("clean", note="calm lines of the currents"),
    "sefid-rud_20250824": Recipe("mud", note="a front between river water and the sea"),
    "kura-mouth_20250718": Recipe("cloud", clouds=True, unknown=([(0, 300), (90, 300), (110, 700), (0, 700)],)),
    "north-open_20250223": Recipe("cloud", unknown=(), note="ice"),
    "bautino_20260325": Recipe("cloud", clouds=True, note="a veil of cloud"),
}
CLOUDY = """guneshli_20250310 guneshli_20260116 guneshli_20260708 cheleken_20250101 cheleken_20250307 cheleken_20251010 cheleken_20251217
cheleken_20260727 oil-rocks_20250104 oil-rocks_20250419 oil-rocks_20251021 oil-rocks_20260111 oil-rocks_20260921 oil-rocks_20261225
route-north_20260411 route-north_20260713 route-south_20250728 route-south_20251031 route-south_20260411 sefid-rud_20251016
sefid-rud_20260921 kashagan_20250402 kashagan_20251205 kashagan_20261018 kalamkas_20250618 volga-east_20250929""".split()
ALWAYS_MUDDY = ("ural-mouth", "volga-east", "north-open", "kalamkas", "kashagan")
DAY_WITHOUT_CLOUDS = "oil-rocks_20260916"
WITH_LAND = ("aktau", "chilov", "baku-bay", "kura-mouth", "ural-mouth", "kashagan", "volga-east")
EXAM = ("chilov", "route-south", "cheleken", "kashagan", "aktau", "kura-mouth",
        "oil-rocks_20250516", "oil-rocks_20250804", "oil-rocks_20250807", "oil-rocks_20260111", "oil-rocks_20261225")


def recipe_of(window: str) -> Recipe:
    return RECIPES.get(window) or Recipe("cloud" if window in CLOUDY else "", clouds=window in CLOUDY)


def inside(outlines: Tuple[Outline, ...], shape: Tuple[int, int]) -> np.ndarray:
    if not outlines:
        return np.zeros(shape, bool)
    return rasterize([{"type": "Polygon", "coordinates": [[*line, line[0]]]} for line in outlines], out_shape=shape).astype(bool)


def bright_things(bands: np.ndarray) -> np.ndarray:
    """The platforms of Oil Rocks, from a day with a dark sea and no clouds."""
    swir = bands[SWIR]
    return ndimage.binary_dilation(swir > np.median(swir) + 0.006, iterations=2)


def label(window: str, bands: np.ndarray, clear: np.ndarray, film: Optional[np.ndarray], platforms: np.ndarray) -> np.ndarray:
    """The kind of each pixel. `film` is what the earlier network takes for oil."""
    recipe, shape = recipe_of(window), clear.shape
    seen = np.isfinite(bands).all(axis=0)
    difference = ndimage.uniform_filter(np.nan_to_num(bands[RED] - bands[NARROW_NIR]), 5)       # waves glitter
    kinds = np.full(shape, UNKNOWN, np.uint8)
    kinds[difference < SEEN_AS_CLEAR] = WATER
    kinds[difference >= SEEN_AS_MUD] = MUD
    kinds[(bands[EDGE] > PLANTS * bands[RED]) & (difference >= 0.005)] = UNKNOWN
    swir = ndimage.uniform_filter(np.nan_to_num(bands[SWIR]), 3)

    if recipe.note == "ice":
        kinds[:] = CLOUD
    elif recipe.clouds:
        sea = np.percentile(swir[seen], 8)
        bright, near = swir > sea + 0.020, swir > sea + 0.007
        kinds[ndimage.binary_dilation(near, iterations=2)] = UNKNOWN
        kinds[bright | (~clear & near)] = CLOUD
        dark = bands[GREEN] < 0.75 * np.median(bands[GREEN][seen & ~near])          # shadows of clouds
        kinds[ndimage.binary_dilation(dark, iterations=2) & (kinds != CLOUD)] = UNKNOWN
    else:
        kinds[~clear] = UNKNOWN
        # Ships, platforms, small clouds and land stand out in the infrared.
        usual = ndimage.median_filter(swir[::10, ::10], 15).repeat(10, 0).repeat(10, 1)[:shape[0], :shape[1]]
        limit = usual + 0.03 if not window.startswith(WITH_LAND) else np.percentile(swir[seen], 20) + 0.03
        kinds[ndimage.binary_dilation(swir > limit, iterations=4)] = UNKNOWN
        if window.startswith(WITH_LAND):
            land = ndimage.binary_opening(swir > np.percentile(swir[seen], 20) + 0.05, iterations=3)
            kinds[ndimage.binary_dilation(land, iterations=25)] = UNKNOWN           # 500 m of shallow water

    if recipe.films:
        around, keep = inside(recipe.films, shape), kinds == CLOUD
        own = ndimage.binary_opening(film, np.ones((2, 2))) & around & ~keep
        kinds[around & ~keep] = UNKNOWN
        kinds[own] = OIL
    if window.startswith(ALWAYS_MUDDY):         # what looks clean there is land or water with plants
        kinds[kinds == WATER] = UNKNOWN
    if window.startswith("oil-rocks"):
        kinds[platforms] = UNKNOWN
    kinds[inside(recipe.unknown, shape)] = UNKNOWN
    kinds[~seen] = UNKNOWN
    return kinds


def suggested(bands: np.ndarray, network: Path) -> np.ndarray:
    import torch
    from model import PhotoNet
    model = PhotoNet([0] * 11, [1] * 11)
    model.load_state_dict(torch.load(network, weights_only=True))
    model.eval()
    height, width = bands.shape[1:]
    padded = np.pad(np.nan_to_num(bands, nan=0.02), ((0, 0), (0, -height % 8), (0, -width % 8)), mode="edge")
    with torch.no_grad():
        return (model(torch.tensor(padded[None])).softmax(1)[0, OIL, :height, :width] > 0.5).numpy()


def main(folder: Path, network: Path) -> None:
    (HERE / "masks").mkdir(exist_ok=True)
    rows = []
    with (HERE / "windows.csv").open(encoding="utf-8") as file:
        windows = [row["window"] for row in csv.DictReader(file)]
    platforms = bright_things(np.load(folder / f"{DAY_WITHOUT_CLOUDS}.npz")["bands"].astype(np.float32))
    for window in sorted(windows):
        stored = np.load(folder / f"{window}.npz")
        bands, recipe = stored["bands"].astype(np.float32), recipe_of(window)
        kinds = label(window, bands, stored["clear"], suggested(bands, network) if recipe.films else None,
                      platforms)
        with rasterio.open(HERE / "masks" / f"{window}.png", "w", driver="PNG", height=kinds.shape[0], width=kinds.shape[1],
                           count=1, dtype="uint8") as file:
            file.write(kinds, 1)
        count = np.bincount(kinds.ravel(), minlength=256) / kinds.size
        shows = recipe.shows or ("mud" if count[MUD] > count[WATER] else "clean")
        rows.append({"window": window, "shows": shows, "list": "exam" if window.startswith(EXAM) else "learn",
                     **{name: round(float(count[kind]), 3) for name, kind in
                        (("water", WATER), ("oil", OIL), ("mud", MUD), ("cloud", CLOUD), ("unknown", UNKNOWN))},
                     "note": recipe.note})
    with (HERE / "labels.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
