"""How good marks for oil are, counted the way a user of the backend meets them: find by find."""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np
from scipy import ndimage

from images import KM2, SMALLEST_KM2

FOUND = 0.1                 # an image counts as a hit if at least this share of its oil is marked


def regions(marked: np.ndarray, smallest_km2: float = SMALLEST_KM2) -> np.ndarray:
    """Only the marked places that are large enough for the backend."""
    result = np.zeros_like(marked, dtype=bool)
    for one, kept in zip(marked, result):
        numbers, count = ndimage.label(one, np.ones((3, 3)))
        large = np.bincount(numbers.ravel()) * KM2 >= smallest_km2
        large[0] = False
        kept[:] = large[numbers]
    return result


def measure(marked: np.ndarray, oil: np.ndarray, kinds: np.ndarray) -> Dict[str, float]:
    """Shares of images: with oil that was found, and without oil but with a mark. And of area on the images with oil."""
    size = oil.sum((1, 2)) * KM2
    large, both = size >= SMALLEST_KM2, (marked & oil).sum((1, 2)) * KM2
    alarm = marked.any((1, 2))
    return {"found": float((both[large] >= FOUND * size[large]).mean()),
            "alarm_lookalike": float(alarm[kinds == "lookalike"].mean()), "alarm_plain": float(alarm[kinds == "plain"].mean()),
            "area_found": float(both[large].sum() / size[large].sum()),
            "area_right": float(both[large].sum() / max(1e-9, marked[large].sum() * KM2)),
            "images_with_oil": int(large.sum())}


def describe(marked: np.ndarray, oil: np.ndarray, kinds: np.ndarray) -> str:
    result = measure(marked, oil, kinds)
    return (f"oil found in {result['found']:.0%}, false on look-alikes {result['alarm_lookalike']:.0%}, on plain sea "
            f"{result['alarm_plain']:.0%}; area found {result['area_found']:.0%}, right {result['area_right']:.0%}")


def agreement(rules: np.ndarray, network: np.ndarray, oil: np.ndarray, enough: float) -> Dict[str, Tuple[int, int]]:
    """With how many of the right and of the wrong finds of the rules the network agrees, and how many there are.
    It agrees if it marks `enough` of a find. A find is right if at least a tenth of it is oil."""
    counts = {"right": [0, 0], "wrong": [0, 0]}
    for marked, sure, real in zip(rules, network, oil):
        numbers, count = ndimage.label(marked, np.ones((3, 3)))
        points, agreed, true = (np.bincount(numbers[where], minlength=count + 1)[1:]
                                for where in (marked, marked & sure, marked & real))
        for right, agrees in zip(10 * true >= points, agreed >= enough * points):
            counts["right" if right else "wrong"][0] += int(agrees)
            counts["right" if right else "wrong"][1] += 1
    return {kind: (agrees, all_) for kind, (agrees, all_) in counts.items()}
