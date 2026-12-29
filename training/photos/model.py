"""
The network for colour photos: which kind of water, or which thing, each pixel shows.

It takes the 11 bands of Sentinel-2 as reflectance, corrected for the air (0 to about 1). Its first
layer has nothing to learn: it works out the colours, and how much a pixel differs from the 50 m,
250 m and 700 m around it. Oil and algae show up as such differences. A small U-Net does the rest.
"""

from __future__ import annotations

from typing import Sequence

import torch
import torch.nn.functional as F
from torch import Tensor, nn

BANDS = ("B01", "B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12")
KINDS = ("water", "oil", "algae", "mud", "floating", "solid", "cloud")      # cloud also stands for haze and ice
COMPARED = (1, 2, 3, 7, 9)      # B02, B03, B04, B08, B11
ROUGHNESS = (0, 2, 3)           # of those: B02, B04, B08


class Surroundings(nn.Module):
    channels = 11 + 8 + 3 * (len(COMPARED) + len(ROUGHNESS))

    def __init__(self, mean: Sequence[float], spread: Sequence[float]):
        super().__init__()
        self.register_buffer("mean", torch.tensor(mean, dtype=torch.float32).view(1, -1, 1, 1))
        self.register_buffer("spread", torch.tensor(spread, dtype=torch.float32).view(1, -1, 1, 1))

    @staticmethod
    def _around(x: Tensor, step: int, reach: int) -> Tensor:
        """The mean over about `step * reach` pixels."""
        small = F.avg_pool2d(x, step, ceil_mode=True, count_include_pad=False) if step > 1 else x
        small = F.avg_pool2d(small, reach, 1, reach // 2, count_include_pad=False)
        if step == 1:
            return small
        return F.interpolate(small, scale_factor=float(step), mode="bilinear", align_corners=False)[
            :, :, :x.shape[2], :x.shape[3]]

    def forward(self, reflectance: Tensor) -> Tensor:
        x = torch.log(reflectance.clamp(1e-4, 2.0))
        parts = [(x - self.mean) / self.spread, 2 * torch.stack([
            x[:, 2] - x[:, 1], x[:, 3] - x[:, 2], x[:, 4] - x[:, 3], x[:, 7] - x[:, 3], x[:, 7] - x[:, 4],
            x[:, 9] - x[:, 7], x[:, 10] - x[:, 9], x[:, 5] - 0.5 * (x[:, 4] + x[:, 6])], 1)]
        some = x[:, list(COMPARED)]
        rough = some[:, list(ROUGHNESS)]
        for step, reach in ((1, 5), (5, 5), (10, 7)):
            around = self._around(some, step, reach)
            parts.append(4 * (some - around))
            variance = self._around(rough * rough, step, reach) - around[:, list(ROUGHNESS)] ** 2
            parts.append(4 * torch.sqrt(variance.clamp(min=1e-8)))
        return torch.cat(parts, 1).clamp(-10, 10)


def _block(before: int, after: int) -> nn.Sequential:
    layers = []
    for channels in (before, after):
        layers += [nn.Conv2d(channels, after, 3, padding=1, bias=False), nn.GroupNorm(8, after), nn.ReLU(True)]
    return nn.Sequential(*layers)


class PhotoNet(nn.Module):
    def __init__(self, mean: Sequence[float], spread: Sequence[float], widths: Sequence[int] = (32, 48, 64, 96)):
        super().__init__()
        self.surroundings = Surroundings(mean, spread)
        channels = [Surroundings.channels, *widths]
        self.down = nn.ModuleList(_block(a, b) for a, b in zip(channels, channels[1:]))
        self.up = nn.ModuleList(nn.Conv2d(b, a, 1) for a, b in zip(widths, widths[1:]))
        self.join = nn.ModuleList(_block(2 * a, a) for a in widths[:-1])
        self.last = nn.Sequential(nn.Dropout2d(0.1), nn.Conv2d(widths[0], len(KINDS), 1))

    def forward(self, reflectance: Tensor) -> Tensor:
        """The scores of the kinds, before softmax. Height and width must be multiples of 8."""
        x, kept = self.surroundings(reflectance), []
        for block in self.down:
            if kept:
                x = F.max_pool2d(x, 2)
            x = block(x)
            kept.append(x)
        for level in reversed(range(len(self.join))):
            x = F.interpolate(self.up[level](x), scale_factor=2.0, mode="nearest")
            x = self.join[level](torch.cat([x, kept[level]], 1))
        return self.last(x)
