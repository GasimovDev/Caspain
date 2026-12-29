"""
Trains the network for colour photos.

    python photos/train.py <folder of MADOS> <folder of the Caspian windows> <result.pt> [<minutes> [<threads> [<seed>
                           [<folder of ordinary pieces> <network.pt to start from>]]]]

It learns only from the lists "learn". A third of each step are pieces of Caspian windows. The
list "tune" of MADOS shows on the way how good it is. The lists "exam" are not touched here.
With the last two arguments it goes on from a trained network, and also learns from pieces without oil.
"""

from __future__ import annotations

import copy
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import torch
import torch.nn.functional as F

from data import NOT_OIL, UNKNOWN, Tiles, Window, caspian, mados, ordinary
from model import KINDS, PhotoNet

# The middle and spread of the logarithm of the reflectance in MADOS, band by band.
MEAN = (-2.92, -3.07, -3.33, -3.64, -3.73, -3.75, -3.69, -3.85, -3.76, -4.31, -4.63)
SPREAD = (0.39, 0.47, 0.65, 0.82, 0.87, 0.92, 0.92, 0.98, 0.98, 1.23, 1.28)
SIDE = 120                                  # pixels of a tile
PUBLIC, OURS, ORDINARY = 14, 8, 8           # tiles and pieces in each step
RATE, RATE_AGAIN = 3e-3, 1e-3               # the second when it goes on from a trained network
HARDEST = 0.05                              # of the pixels without oil count as much as all of them together
OIL = KINDS.index("oil")
RARE = 0.35                                 # 0 counts every pixel the same, 1 every kind the same
# How often tiles are drawn that have a kind, and windows that show something.
DRAWN = {"water": 1.5, "oil": 1.5, "algae": 0.6, "mud": 1.0, "floating": 0.6, "solid": 0.5, "cloud": 0.0}
WINDOWS = {"film": 0.35, "cloud": 0.30, "clean": 0.25, "mud": 0.10}
Batch = Tuple[np.ndarray, np.ndarray]


class Drawer:
    """Draws tiles and pieces of windows, turned and changed a little."""

    def __init__(self, tiles: Tiles, windows: List[Window], seed: int, pieces: Optional[np.ndarray] = None):
        self._random = np.random.default_rng(seed)
        self._pieces = pieces
        self._tiles = tiles
        self._learn = np.flatnonzero((tiles.lists == "learn") & (tiles.kinds != UNKNOWN).any((1, 2)))
        has = np.array([[(tiles.kinds[tile] == kind).any() for kind in range(len(KINDS))] for tile in self._learn])
        often = (has * np.array([DRAWN[name] for name in KINDS]) / np.maximum(has.sum(0), 1)).sum(1)
        self._often = 0.5 * often / often.sum() + 0.5 / len(self._learn)
        self._windows: Dict[str, List[Tuple[Window, np.ndarray]]] = {}
        for window in windows:
            if window.list == "learn" and window.shows in WINDOWS and (window.kinds != UNKNOWN).any():
                self._windows.setdefault(window.shows, []).append((window, np.argwhere(window.kinds != UNKNOWN)))

    def public(self) -> Batch:
        tile = self._random.choice(self._learn, p=self._often)
        return self._changed(self._tiles.colours[tile], self._tiles.kinds[tile])

    def ours(self) -> Batch:
        shows = self._random.choice(list(WINDOWS), p=list(WINDOWS.values()))
        window, known = self._windows[shows][self._random.integers(len(self._windows[shows]))]
        if shows == "film" and self._random.random() < 0.7:
            films = np.argwhere(window.kinds == KINDS.index("oil"))
            known = films if len(films) else known
        middle = known[self._random.integers(len(known))]
        top, left = (int(np.clip(at - self._random.integers(10, SIDE - 10), 0, side - SIDE))
                     for at, side in zip(middle, window.kinds.shape))
        return self._changed(window.colours[:, top:top + SIDE, left:left + SIDE], window.kinds[top:top + SIDE, left:left + SIDE])

    def ordinary(self) -> Batch:
        piece = self._pieces[self._random.integers(len(self._pieces))]
        top, left = self._random.integers(0, piece.shape[1] - SIDE + 1, 2)
        return self._changed(piece[:, top:top + SIDE, left:left + SIDE], np.full((SIDE, SIDE), NOT_OIL, np.uint8))

    def _changed(self, colours: np.ndarray, kinds: np.ndarray) -> Batch:
        random, turns = self._random, self._random.integers(4)
        colours, kinds = np.rot90(colours.astype(np.float32), turns, (1, 2)), np.rot90(kinds, turns)
        if random.random() < 0.5:
            colours, kinds = colours[:, :, ::-1], kinds[:, ::-1]
        colours = colours * np.exp(random.normal(0, 0.2) + random.normal(0, 0.05, (len(colours), 1, 1)))
        if random.random() < 0.35:                      # haze, or the glitter of the sun
            colours = colours + random.exponential(0.01)
        if random.random() < 0.3:                       # waves that glitter: all bands get brighter in the same pixels
            colours = colours + random.exponential(0.004) * random.normal(0, 1, kinds.shape)
        return colours.astype(np.float32), kinds.astype(np.int64)


def look(model: PhotoNet, colours: np.ndarray, at_once: int = 24) -> np.ndarray:
    """The chance of each kind, for tiles or one window."""
    result = []
    with torch.no_grad(), torch.autocast("cpu", torch.bfloat16):
        for start in range(0, len(colours), at_once):
            piece = torch.tensor(colours[start:start + at_once].astype(np.float32)).to(memory_format=torch.channels_last)
            result.append(model(piece).float().softmax(1).numpy())
    return np.concatenate(result)


def f1(chances: np.ndarray, kinds: np.ndarray) -> Dict[str, float]:
    known = kinds != UNKNOWN
    count = np.bincount(kinds[known].astype(int) * len(KINDS) + chances.argmax(1)[known], minlength=len(KINDS) ** 2)
    table = count.reshape(len(KINDS), -1)
    return {name: round(float(2 * table[k, k] / max(1, table[k].sum() + table[:, k].sum())), 3)
            for k, name in enumerate(KINDS) if table[k].any()}


def loss_of(scores: torch.Tensor, kinds: torch.Tensor, weight: torch.Tensor) -> torch.Tensor:
    """Every tile counts the same, unless it has very few known pixels. Pieces without oil only teach what is not oil."""
    ordinary = (kinds == NOT_OIL).all(2).all(1)
    if ordinary.any():
        wrong = -torch.log1p(-scores[ordinary].softmax(1)[:, OIL].clamp(max=0.999)).flatten(1)
        hardest = wrong.topk(round(HARDEST * wrong.shape[1]), 1).values
        named = loss_of(scores[~ordinary], kinds[~ordinary], weight) if not ordinary.all() else 0.0
        return named + wrong.mean() + hardest.mean()
    each = F.cross_entropy(scores, kinds, weight=weight, ignore_index=UNKNOWN, reduction="none", label_smoothing=0.03)
    known = (kinds != UNKNOWN).sum((1, 2))
    return (each.sum((1, 2)) / known.clamp(min=1) * (known / 60).clamp(max=1)).mean()


def train(tiles: Tiles, windows: List[Window], target: Path, minutes: float, seed: int, pieces: Optional[np.ndarray] = None,
          start: Optional[Path] = None) -> PhotoNet:
    torch.manual_seed(seed)
    draw = Drawer(tiles, windows, seed, pieces)
    model = PhotoNet(MEAN, SPREAD).to(memory_format=torch.channels_last)
    if start:
        model.load_state_dict(torch.load(start, weights_only=True))
    steady = copy.deepcopy(model).eval()                # the moving average of the weights, which is what we keep
    optimizer = torch.optim.AdamW(model.parameters(), RATE, weight_decay=0.05)
    learned = tiles.kinds[(tiles.lists == "learn")]
    count = np.bincount(learned[learned != UNKNOWN], minlength=len(KINDS)).astype(float)
    count[KINDS.index("cloud")] = count[0] / 2
    weight = torch.tensor((count[0] / count) ** RARE, dtype=torch.float32)
    tune = np.flatnonzero((tiles.lists == "tune") & (tiles.kinds != UNKNOWN).any((1, 2)))
    began, step = time.time(), 0
    while (done := (time.time() - began) / 60 / minutes) < 1:
        for group in optimizer.param_groups:
            group["lr"] = (RATE_AGAIN if start else RATE) * min(1, step / 80 + 0.02) * (0.5 + 0.5 * np.cos(np.pi * done))
        batch = [draw.public() for _ in range(PUBLIC)] + [draw.ours() for _ in range(OURS)]
        batch += [draw.ordinary() for _ in range(ORDINARY if pieces is not None else 0)]
        kinds = torch.tensor(np.stack([kinds for _, kinds in batch]))
        with torch.autocast("cpu", torch.bfloat16):
            scores = model(torch.tensor(np.stack([colours for colours, _ in batch])).to(memory_format=torch.channels_last))
        loss = loss_of(scores.float(), kinds, weight)
        optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        step += 1
        with torch.no_grad():
            for kept, new in zip(steady.parameters(), model.parameters()):
                kept.lerp_(new, 1 - min(0.997, step / (step + 20)))
        if step % 250 == 0:
            torch.save(steady.state_dict(), target)
            print(step, f"{done:.0%} loss {loss.item():.3f}", f1(look(steady, tiles.colours[tune]), tiles.kinds[tune]), flush=True)
    torch.save(steady.state_dict(), target)
    print("end", step, f1(look(steady, tiles.colours[tune]), tiles.kinds[tune]), flush=True)
    return steady


def main(arguments: Sequence[str]) -> None:
    public, ours, target = (Path(argument) for argument in arguments[:3])
    minutes, threads, seed = (kind(value) for kind, value in zip((float, int, int), [*arguments[3:6], *("40", "4", "1")[len(arguments[3:6]):]]))
    torch.set_num_threads(threads)
    more = (ordinary(Path(arguments[6])), Path(arguments[7])) if len(arguments) > 6 else ()
    train(mados(public), caspian(ours), target, minutes, seed, *more)


if __name__ == "__main__":
    main(sys.argv[1:])
