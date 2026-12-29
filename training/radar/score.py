"""How good marks for oil are, counted the way a user of the backend meets them: find by find."""

from __future__ import annotations

from typing import Dict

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
