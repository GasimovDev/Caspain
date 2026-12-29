"""
Trains the network for radar images.

    python radar/train.py <folder of the radar images> <folder of the oil masks> <result.pt> [<minutes> [<threads> [<seed>
                          [<folder of ordinary images> <network.pt to start from>]]]]

With the last two arguments it goes on from a trained network, and also learns from ordinary images of the Caspian.
It learns only from the list "learn". The list "tune" shows on the way how it does compared with
the fixed rules. The list "exam" is not touched here.
"""

from __future__ import annotations

import copy
import sys
import time
from pathlib import Path
from typing import Optional, Sequence, Tuple

import numpy as np
import torch
import torch.nn.functional as F
from scipy import ndimage

from images import KM2, SMALLEST_KM2, Images, read, with_ordinary
from model import RadarNet
from score import describe, regions

STEP = {"oil": 4, "lookalike": 3, "plain": 1, "ordinary": 4}    # images of each kind in one step
RATE, RATE_AGAIN = 2e-3, 7e-4                       # the second when it goes on from a trained network
OIL_WEIGHT = 3.0
LEAST = round(SMALLEST_KM2 / KM2)                   # pixels
PASTED = 0.5                                        # of the ordinary images get a slick from another image
DARKEST = np.array([-32, -38])[:, None, None]       # dB, of VV and VH. A slick does not get darker than that


def with_slick(db: np.ndarray, known: np.ndarray, source: np.ndarray, oil: np.ndarray, source_known: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """An image with the slick of another one: it gets as much darker as the slick is darker than the sea around it."""
    around = np.median(source[:, source_known & ~oil], axis=1)[:, None, None]
    inside = np.maximum(ndimage.uniform_filter(oil.astype(np.float32), 3), 1e-3)
    darker = np.stack([ndimage.uniform_filter(np.where(oil, band, 0), 3) / inside for band in source - around])
    here = oil & known
    return np.where(here, np.minimum(db, np.maximum(db + darker, DARKEST)), db).astype(np.float32), here


def draw(images: Images, learn: dict, random: np.random.Generator) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Images for one step, turned and changed a little, with their oil and what is known."""
    all_db, all_oil, all_known = [], [], []
    for number in np.concatenate([random.choice(learn[kind], STEP[kind], replace=False) for kind in learn]):
        turns, flip = random.integers(4), slice(None, None, -1 if random.random() < 0.5 else 1)
        db, oil, known = images.db[number].astype(np.float32), images.oil[number], images.known[number]
        if images.kinds[number] == "ordinary" and random.random() < PASTED:
            other = random.choice(learn["oil"])
            db, oil = with_slick(db, known, images.db[other].astype(np.float32), images.oil[other], images.known[other])
        db, oil, known = (np.rot90(part, turns, (-2, -1))[..., flip] for part in (db, oil, known))
        db = db + random.normal(0, 1.5) + random.normal(0, 0.5, (2, 1, 1))
        if random.random() < 0.3:                   # more grain, as with less averaging
            db = db + random.normal(0, random.uniform(0, 1.0), db.shape)
        all_db.append(db.astype(np.float32)), all_oil.append(oil), all_known.append(known)
    return tuple(torch.tensor(np.stack(parts).astype(np.float32)) for parts in (all_db, all_oil, all_known))


def loss_of(scores: torch.Tensor, oil: torch.Tensor, known: torch.Tensor) -> torch.Tensor:
    """Every pixel, the overlap of the outlines, and whether the image as a whole is taken for one with oil."""
    each = (F.binary_cross_entropy_with_logits(scores, oil, reduction="none", pos_weight=torch.tensor(OIL_WEIGHT)) * known).mean()
    chance = scores.sigmoid() * known
    overlap = 1 - (2 * (chance * oil).sum() + 1) / (chance.sum() + (oil * known).sum() + 1)
    has = oil.sum((1, 2)) >= LEAST
    clean = oil.sum((1, 2)) == 0
    top = (scores - 20 * (1 - known)).flatten(1).topk(LEAST, dim=1).values.mean(1)
    whole = F.binary_cross_entropy_with_logits(top[has | clean], has[has | clean].float())
    return each + overlap + 0.3 * whole


def look(model: RadarNet, db: np.ndarray, at_once: int = 16) -> np.ndarray:
    with torch.no_grad(), torch.autocast("cpu", torch.bfloat16):
        return np.concatenate([model(torch.tensor(db[start:start + at_once].astype(np.float32)).to(memory_format=torch.channels_last))
                               .float().sigmoid().numpy()[:, 0] for start in range(0, len(db), at_once)])


def train(images: Images, target: Path, minutes: float, seed: int, start: Optional[Path] = None) -> None:
    torch.manual_seed(seed)
    random = np.random.default_rng(seed)
    model = RadarNet().to(memory_format=torch.channels_last)
    if start:
        model.load_state_dict(torch.load(start, weights_only=True))
    steady = copy.deepcopy(model).eval()            # the moving average of the weights, which is what we keep
    optimizer = torch.optim.AdamW(model.parameters(), RATE, weight_decay=0.05)
    learn = {kind: np.flatnonzero((images.lists == "learn") & (images.kinds == kind) & (images.oil.any((1, 2)) | (images.kinds != "oil")))
             for kind in STEP if (images.kinds == kind).any()}
    tune = np.flatnonzero(images.lists == "tune")
    began, step = time.time(), 0

    def report(name: object) -> None:
        torch.save(steady.state_dict(), target)
        chance = look(steady, images.db[tune])
        for limit in (0.3, 0.5, 0.7):
            print(name, f"{done:.0%} above {limit}:", describe(regions((chance >= limit) & images.known[tune]), images.oil[tune], images.kinds[tune]), flush=True)

    while (done := (time.time() - began) / 60 / minutes) < 1:
        for group in optimizer.param_groups:
            group["lr"] = (RATE_AGAIN if start else RATE) * min(1, step / 80 + 0.02) * (0.5 + 0.5 * np.cos(np.pi * done))
        db, oil, known = draw(images, learn, random)
        with torch.autocast("cpu", torch.bfloat16):
            scores = model(db.to(memory_format=torch.channels_last))
        loss = loss_of(scores.float()[:, 0], oil, known)
        optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        step += 1
        with torch.no_grad():
            for kept, new in zip(steady.parameters(), model.parameters()):
                kept.lerp_(new, 1 - min(0.997, step / (step + 20)))
        if step % 400 == 0:
            report(step)
    report(f"end {step}")


def main(arguments: Sequence[str]) -> None:
    folder, masks, target = (Path(argument) for argument in arguments[:3])
    minutes, threads, seed = (kind(value) for kind, value in zip((float, int, int), [*arguments[3:6], *("60", "4", "1")[len(arguments[3:6]):]]))
    torch.set_num_threads(threads)
    images = read(folder, masks)
    if len(arguments) > 6:
        train(with_ordinary(images, Path(arguments[6])), target, minutes, seed, Path(arguments[7]))
    else:
        train(images, target, minutes, seed)


if __name__ == "__main__":
    main(sys.argv[1:])
