"""
Compares the network for radar images with the fixed rules of the backend.

    python radar/compare.py <folder of the radar images> <folder of the oil masks> <network.pt> tune|exam [<limit>]

Both get the same images, without wind, ice or a shore, because those are not published with them.
"tune" shows the network for several limits, alone, together with the rules, and as a second opinion on
the finds of the rules. The limit is chosen from that. "exam" is looked at once, with that limit.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Sequence

import numpy as np
import torch
from affine import Affine
from rasterio.features import rasterize
from scipy import ndimage

from images import Images, read
from model import RadarNet
from score import agreement, describe, regions
from train import look

sys.path.append(str(Path(__file__).resolve().parents[2] / "KazakhAI_ML_Gemini"))
from src.detection.detector import DETECTOR, find_patches  # noqa: E402
from src.detection.kind import AGREES  # noqa: E402

LIMITS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)


def by_the_rules(images: Images, chosen: np.ndarray) -> np.ndarray:
    """What the fixed rules mark, with a wind of 6 m/s and no ice."""
    size, place = images.known.shape[1:], Affine(40, 0, 0, 0, -40, 0)
    nothing, wind, ice = np.zeros(size, bool), np.full(size, 6, np.float32), np.zeros(size, np.float32)
    marked = np.zeros((len(chosen), *size), bool)
    for number, result in zip(chosen, marked):
        power = 10 ** (images.db[number, 0].astype(np.float32) / 10)
        brightness = (10 * np.log10(np.maximum(ndimage.uniform_filter(power, 3), 1e-6))).astype(np.float32)
        found = find_patches(brightness, images.known[number], nothing, wind, ice, place)
        if found.patches:
            result[:] = rasterize([patch.outline for patch in found.patches], size, transform=place @ Affine.scale(2)).astype(bool)
    return marked


def main(arguments: Sequence[str]) -> None:
    images = read(Path(arguments[0]), Path(arguments[1]))
    network = RadarNet().eval().to(memory_format=torch.channels_last)
    network.load_state_dict(torch.load(arguments[2], weights_only=True))
    chosen = np.flatnonzero(images.lists == arguments[3])
    oil, kinds, known = images.oil[chosen], images.kinds[chosen], images.known[chosen]
    print(arguments[3], {kind: int((kinds == kind).sum()) for kind in ("oil", "lookalike", "plain")})
    rules, chance = by_the_rules(images, chosen), look(network, images.db[chosen])
    print(f"{DETECTOR:22s}", describe(rules, oil, kinds))
    for limit in [float(arguments[4])] if len(arguments) > 4 else LIMITS:
        print(f"network from {limit:<9}", describe(regions((chance >= limit) & known), oil, kinds))
        print("  agrees with finds of the rules (of all)", agreement(rules, (chance >= limit) & known, oil, AGREES))
        if len(arguments) <= 4:
            both = regions(((chance >= limit) | ((chance >= limit / 2) & rules)) & known)
            print(f"  and the rules above {limit / 2:.2f}", describe(both, oil, kinds))


if __name__ == "__main__":
    main(sys.argv[1:])
