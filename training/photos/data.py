"""The colour images for training: tiles of MADOS with their labels, windows of the Caspian with ours, and pieces without oil."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Dict, List, NamedTuple

import numpy as np
import rasterio

from model import KINDS

CASPIAN = Path(__file__).resolve().parents[1] / "caspian"
UNKNOWN = 255
NOT_OIL = 254               # the kind is not known, but it is surely not oil
# The published labels of MADOS, by their number, in our kinds.
MADOS = {1: "floating", 2: "algae", 3: "algae", 4: "floating", 5: "solid", 6: "oil", 7: "water", 8: "mud", 9: "floating",
         10: "mud", 11: "water", 12: "water", 13: "solid", 14: "floating", 15: "floating"}


class Tiles(NamedTuple):
    colours: np.ndarray         # tile, band, row, column: reflectance
    kinds: np.ndarray           # tile, row, column
    lists: np.ndarray           # learn, tune or exam


class Window(NamedTuple):
    name: str
    shows: str
    list: str
    colours: np.ndarray
    kinds: np.ndarray


def halve(colours: np.ndarray, labels: np.ndarray) -> tuple:
    """Tiles of 10 m in pixels of 20 m. A label counts if any of the four pixels has it, the most frequent one first."""
    tiles, bands, rows, columns = colours.shape
    small = np.nan_to_num(colours.astype(np.float32), nan=1e-4).reshape(tiles, bands, rows // 2, 2, columns // 2, 2).mean((3, 5))
    kind_of = np.full(256, UNKNOWN, np.uint8)
    for number, name in MADOS.items():
        kind_of[number] = KINDS.index(name)
    fine = kind_of[labels].reshape(tiles, rows // 2, 2, columns // 2, 2)
    count = np.stack([(fine == kind).sum((2, 4)) for kind in range(len(KINDS))])
    return small.astype(np.float16), np.where(count.any(axis=0), count.argmax(axis=0), UNKNOWN).astype(np.uint8)


def mados(folder: Path) -> Tiles:
    """What fetch_photos.py wrote, at 20 m. The first time takes a minute, then it is kept."""
    kept = folder / "tiles-20m.npz"
    if not kept.exists():
        colours, labels = np.load(folder / "X.npy", mmap_mode="r"), np.load(folder / "Y.npy")
        parts = [halve(np.asarray(colours[start:start + 100]), labels[start:start + 100]) for start in range(0, len(labels), 100)]
        np.savez(kept, colours=np.concatenate([part[0] for part in parts]), kinds=np.concatenate([part[1] for part in parts]))
    stored = np.load(kept)
    return Tiles(stored["colours"], stored["kinds"], np.load(folder / "S.npy"))


def caspian(folder: Path) -> List[Window]:
    """The windows that choose.py wrote, with the labels of labels.py."""
    result = []
    with (CASPIAN / "labels.csv").open(encoding="utf-8") as file:
        rows: List[Dict[str, str]] = list(csv.DictReader(file))
    for row in rows:
        with rasterio.open(CASPIAN / "masks" / f"{row['window']}.png") as file:
            kinds = file.read(1)
        result.append(Window(row["window"], row["shows"], row["list"],
                             np.nan_to_num(np.load(folder / f"{row['window']}.npz")["bands"], nan=0.02), kinds))
    return result


def ordinary(folder: Path) -> np.ndarray:
    """The pieces that ordinary.py wrote: piece, band, row, column."""
    with (CASPIAN / "ordinary.csv").open(encoding="utf-8") as file:
        photos = sorted({row["photo"] for row in csv.DictReader(file)})
    return np.nan_to_num(np.concatenate([np.load(folder / f"{photo}.npz")["pieces"] for photo in photos]), nan=0.02)
