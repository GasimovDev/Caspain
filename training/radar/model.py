"""
The network for radar images: how likely each pixel of 80 m is oil.

It takes VV and VH in dB. Its first layer has nothing to learn: it works out how much a pixel
differs from the 400 m, 2 km and 8 km around it, how rough these are, and how bright the sea is.
So it does not matter how large an image is. A small U-Net does the rest.
"""

from __future__ import annotations

from typing import Sequence

import torch
import torch.nn.functional as F
from torch import Tensor, nn

BANDS = ("VV", "VH")
AROUND = ((1, 5), (4, 7), (8, 13))      # averaged by this many pixels, and then over so many of those
ROUGH = AROUND[:2]
USUAL_DB = 21.0                         # below zero, the usual brightness of the sea in VV


class Surroundings(nn.Module):
    channels = 2 * len(AROUND) + 2 * len(ROUGH) + 1

    @staticmethod
    def _mean(x: Tensor, step: int, reach: int) -> Tensor:
        small = F.avg_pool2d(x, step, ceil_mode=True, count_include_pad=False) if step > 1 else x
        small = F.avg_pool2d(small, reach, 1, reach // 2, count_include_pad=False)
        if step == 1:
            return small
        return F.interpolate(small, scale_factor=float(step), mode="bilinear", align_corners=False)[:, :, :x.shape[2], :x.shape[3]]

    def forward(self, db: Tensor) -> Tensor:
        parts = []
        for scale in AROUND:
            around = self._mean(db, *scale)
            parts.append((db - around) / 3)
            if scale in ROUGH:
                parts.append(torch.sqrt((self._mean(db * db, *scale) - around * around).clamp(min=1e-4)) - 1)
        parts.append((around[:, :1] + USUAL_DB) / 5)
        return torch.cat(parts, 1).clamp(-6, 6)


def _block(before: int, after: int) -> nn.Sequential:
    layers = []
    for channels in (before, after):
        layers += [nn.Conv2d(channels, after, 3, padding=1, bias=False), nn.GroupNorm(8, after), nn.ReLU(True)]
    return nn.Sequential(*layers)


class RadarNet(nn.Module):
    def __init__(self, widths: Sequence[int] = (24, 48, 80, 128)):
        super().__init__()
        self.surroundings = Surroundings()
        channels = [Surroundings.channels, *widths]
        self.down = nn.ModuleList(_block(a, b) for a, b in zip(channels, channels[1:]))
        self.up = nn.ModuleList(nn.Conv2d(b, a, 1) for a, b in zip(widths, widths[1:]))
        self.join = nn.ModuleList(_block(2 * a, a) for a in widths[:-1])
        self.last = nn.Sequential(nn.Dropout2d(0.1), nn.Conv2d(widths[0], 1, 1))

    def forward(self, db: Tensor) -> Tensor:
        """One score for each pixel, before the sigmoid. Height and width must be multiples of 8."""
        x, kept = self.surroundings(db), []
        for block in self.down:
            if kept:
                x = F.max_pool2d(x, 2)
            x = block(x)
            kept.append(x)
        for level in reversed(range(len(self.join))):
            x = F.interpolate(self.up[level](x), scale_factor=2.0, mode="nearest")
            x = self.join[level](torch.cat([x, kept[level]], 1))
        return self.last(x)
