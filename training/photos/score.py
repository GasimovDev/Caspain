"""
How good the network for photos is.

    python photos/score.py <folder of MADOS> <folder of the Caspian windows> <network.pt> tune|exam [<oil from> <algae from>]

With "tune" it shows the F1 on the places of MADOS to tune with, and how many Caspian windows of
the list "learn" would get a find of oil or algae for different limits. The limits are chosen from
that. "exam" is looked at once, with the limits that were chosen. As in the backend, only the open
sea counts, 400 m from the shore, because on land roofs, roads and tanks look like anything.
"""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Sequence

import numpy as np
import torch
from scipy import ndimage

from data import CASPIAN, UNKNOWN, Window, caspian, mados
from model import KINDS, PhotoNet
from train import MEAN, SPREAD, f1, look

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "KazakhAI_ML_Gemini"))
from src.area.area import sea_mask  # noqa: E402

LIMITS = (0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
KM2 = 0.02 ** 2
SHORE = 20                  # pixels of 20 m
SIDE = 700                  # pixels of a window


def finds(chance: np.ndarray, limit: float, smallest_km2: float = 1.0, together: int = 15) -> List[float]:
    """The area of each find, put together as in src/detection/photo.py of the backend."""
    where = ndimage.binary_opening(chance >= limit, np.ones((2, 2)))
    numbers, _ = ndimage.label(ndimage.uniform_filter(where.astype(np.float32), together + 1) > 1e-6, np.ones((3, 3)))
    area = np.bincount(numbers[where], minlength=1) * KM2
    return sorted((float(one) for one in area[1:] if one >= smallest_km2), reverse=True)


def open_sea() -> Dict[str, np.ndarray]:
    """For each window: the pixels that lie in the watched sea, away from the shore."""
    result = {}
    with (CASPIAN / "windows.csv").open(encoding="utf-8") as file:
        for row in csv.DictReader(file):
            left, top = float(row["left"]), float(row["top"])
            west, north = 40 * np.floor(left / 40), 40 * np.ceil(top / 40)      # on the grid of the shoreline
            size = SIDE * 20 + 40
            sea = sea_mask((west, north - size, west + size, north)).repeat(2, 0).repeat(2, 1)
            down, across = round((north - top) / 20), round((left - west) / 20)
            result[row["window"]] = ndimage.minimum_filter(sea, 2 * SHORE + 1, mode="nearest")[down:down + SIDE, across:across + SIDE]
    return result


def windows(network: PhotoNet, chosen: List[Window], limits: Sequence[float]) -> None:
    """For each kind of window: how many get a find, and what the network says about the labelled pixels."""
    count: Dict[tuple, int] = defaultdict(int)
    sea = open_sea()
    for window in chosen:
        chances = look(network, np.pad(window.colours[None], ((0, 0), (0, 0), (0, 4), (0, 4)), mode="edge"))[0][:, :SIDE, :SIDE]
        best = chances.argmax(0)
        chances[:, (best == KINDS.index("cloud")) | ~sea[window.name]] = 0
        share = np.bincount(best.ravel(), minlength=len(KINDS)) / best.size
        known = window.kinds != UNKNOWN
        right = float((best == window.kinds)[known].mean()) if known.any() else float("nan")
        count[window.shows, "windows"] += 1
        told = []
        for name in ("oil", "algae"):
            for limit in limits:
                found = finds(chances[KINDS.index(name)], limit)
                count[window.shows, name, limit] += bool(found)
                if found and limit == limits[0]:
                    told.append(f"{name} {found[0]:.1f} km2")
        print(f"  {window.name:24s} {window.shows:8s} right {right:4.0%} | " + " ".join(
            f"{name} {part:.0%}" for name, part in zip(KINDS, share) if part >= 0.01), "| finds:", ", ".join(told) or "none")
    for shows in sorted({key[0] for key in count}):
        print(f"{shows}: {count[shows, 'windows']} windows; with a find of " + "; ".join(
            f"{name} " + ", ".join(f"{count[shows, name, limit]} from {limit}" for limit in limits) for name in ("oil", "algae")))


def main(arguments: Sequence[str]) -> None:
    public, ours, stored, which = Path(arguments[0]), Path(arguments[1]), arguments[2], arguments[3]
    network = PhotoNet(MEAN, SPREAD).eval().to(memory_format=torch.channels_last)
    network.load_state_dict(torch.load(stored, weights_only=True))
    tiles = mados(public)
    chosen = np.flatnonzero((tiles.lists == which) & (tiles.kinds != UNKNOWN).any((1, 2)))
    chances, kinds = look(network, tiles.colours[chosen]), tiles.kinds[chosen]
    print("MADOS", which, len(chosen), "tiles:", f1(chances, kinds))
    known = kinds != UNKNOWN
    for name in ("oil", "algae"):
        chance, true = chances[:, KINDS.index(name)][known], kinds[known] == KINDS.index(name)
        print(f"  {name}: " + "; ".join(f"from {limit}: found {true[chance >= limit].sum() / true.sum():.0%}, right "
                                        f"{true[chance >= limit].mean():.0%}" for limit in LIMITS))
    limits = tuple(float(one) for one in arguments[4:6]) if which == "exam" else LIMITS
    windows(network, [window for window in caspian(ours) if window.list == ("exam" if which == "exam" else "learn")], limits)


if __name__ == "__main__":
    main(sys.argv[1:])
