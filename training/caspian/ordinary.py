"""
Downloads pieces of ordinary photos of the Caspian without oil, most of them with clouds.

    python caspian/ordinary.py <result folder>

The first network took small clouds, thin high clouds and trails of aircraft for oil, because the
public photos show few of them. In these pieces nobody sees oil, so the network learns what oil is
not. Which photos and places is in caspian/ordinary.csv. Photos of the sea around Baku and Oil Rocks
are not among them, because films are common there. It takes about a minute for each photo.
"""

from __future__ import annotations

import csv
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "KazakhAI_ML_Gemini"))
from src.images.sentinel2 import read_details, read_photo, scene_from, watched_tiles  # noqa: E402

SIDE = 256                  # pixels of 20 m


def main(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    places: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
    with (HERE / "ordinary.csv").open(encoding="utf-8") as file:
        for row in csv.DictReader(file):
            places[row["photo"]].append((int(row["row"]), int(row["column"])))
    for number, (name, corners) in enumerate(places.items(), 1):
        if (target / f"{name}.npz").exists():
            continue
        scene = scene_from(name)
        with tempfile.TemporaryDirectory(dir=target) as folder:
            photo = read_photo(scene, read_details(scene), watched_tiles()[scene.tile], Path(folder))
            pieces = [photo.bands(slice(row, row + SIDE), slice(column, column + SIDE)) for row, column in corners]
            np.savez(target / f"{name}.npz", pieces=np.stack(pieces).astype(np.float16))
        print(f"{number} of {len(places)}: {name}", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
