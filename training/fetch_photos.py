"""
Downloads the labelled colour images (MADOS) and packs them for training.

    python fetch_photos.py <folder>

writes four files into the folder: X.npy, the reflectance in 11 bands for each tile of 240 by 240
pixels of 10 m. Y.npy, the published label of each pixel, 0 where there is none. S.npy, the list of
each tile (learn, tune or exam), as published. N.npy, its name.
"""

from __future__ import annotations

import hashlib
import re
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache, partial
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
from rasterio.io import MemoryFile

from fetch_radar import ask

URL = "https://zenodo.org/records/10664073/files/MADOS.zip"
PUBLISHED = "1076b25d2797be3095d82a61105c7380"
PART = 32 * 1024 * 1024
SIZE = 240
LISTS = {"train": "learn", "val": "tune", "test": "exam"}
# The bands of Sentinel-2A and 2B have slightly different wavelengths, which are in the names.
# This is the order B01, B02, B03, B04, B05, B06, B07, B08, B8A, B11, B12.
BANDS = (("60", "44[23]"), ("10", "49[02]"), ("10", "5(59|60)"), ("10", "665"), ("20", "70[45]"),
         ("20", "7(39|40)"), ("20", "78[03]"), ("10", "833"), ("20", "86[45]"), ("20", "161[04]"), ("20", "2(186|202)"))


def download(target: Path) -> None:
    size = ask(URL, 0, 0)[1]
    starts = range(0, size, PART)
    with ThreadPoolExecutor(6) as pool, target.open("wb") as file:
        for data, _ in pool.map(lambda start: ask(URL, start, min(size, start + PART) - 1), starts):
            file.write(data)


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "md5").hexdigest()


def tile_files(names: List[str]) -> Dict[str, List[str]]:
    """For each tile the names of its 11 bands, in the order of BANDS, and of its labels."""
    have: Dict[Tuple[str, str], Dict[str, str]] = {}
    for name in names:
        found = re.fullmatch(r"MADOS/Scene_(\d+)/(\d+)/Scene_\1_L2R_(?:rhorc_(\d+)|(cl))_(\d+)\.tif", name)
        if found:
            scene, metres, wave, label, tile = found.groups()
            have.setdefault((scene, tile), {})["labels" if label else f"{metres}/{wave}"] = name
    result = {}
    for (scene, tile), files in sorted(have.items(), key=lambda item: (int(item[0][0]), int(item[0][1]))):
        bands = [next(files[key] for key in files if re.fullmatch(f"{metres}/(?:{wave})", key)) for metres, wave in BANDS]
        result[f"Scene_{scene}_{tile}"] = [*bands, files["labels"]]
    return result


@lru_cache(maxsize=1)
def opened(archive: Path) -> zipfile.ZipFile:
    """Once per process, because reading the list of 56,760 files takes longer than a tile."""
    return zipfile.ZipFile(archive)


def read_tile(archive: Path, files: List[str]) -> Tuple[np.ndarray, np.ndarray]:
    layers = []
    for name in files:
        with MemoryFile(opened(archive).read(name)) as memory, memory.open(driver="GTiff") as image:
            layer = image.read(1)
        times = SIZE // layer.shape[0]
        layers.append(np.kron(layer, np.ones((times, times), layer.dtype)))
    return np.stack(layers[:-1]).astype(np.float16), layers[-1].astype(np.uint8)


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / "MADOS.zip"
    if not archive.exists():
        download(archive)
    if checksum(archive) != PUBLISHED:
        raise SystemExit("The download is damaged. Delete MADOS.zip and start again.")
    with zipfile.ZipFile(archive) as source:
        tiles = tile_files(source.namelist())
        lists = {name: ours for theirs, ours in LISTS.items()
                 for name in source.read(f"MADOS/splits/{theirs}_X.txt").decode().split()}
    colours = np.lib.format.open_memmap(folder / "X.npy", "w+", np.float16, (len(tiles), len(BANDS), SIZE, SIZE))
    labels = np.zeros((len(tiles), SIZE, SIZE), np.uint8)
    with ProcessPoolExecutor() as pool:
        for number, (colour, label) in enumerate(pool.map(partial(read_tile, archive), tiles.values(), chunksize=16)):
            colours[number], labels[number] = colour, label
    colours.flush()
    np.save(folder / "Y.npy", labels)
    np.save(folder / "S.npy", np.array([lists[name] for name in tiles]))
    np.save(folder / "N.npy", np.array(list(tiles)))
    print(len(tiles), "tiles,", {name: list(lists.values()).count(name) for name in LISTS.values()})


if __name__ == "__main__":
    main(Path(sys.argv[1]))
