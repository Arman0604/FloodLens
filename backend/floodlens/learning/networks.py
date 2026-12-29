"""Compact three-level nested U-Net and atrous encoder/decoder for two SAR bands."""

import torch
from torch import Tensor, nn
from torch.nn import functional as F

from .model import block


def up(x: Tensor, skip: Tensor) -> Tensor:
    result: Tensor = F.interpolate(x, size=skip.shape[-2:], mode="bilinear", align_corners=False)
    return result


class NestedUNet(nn.Module):
    def __init__(self, w: int):
        super().__init__()
        self.first = block(2, w)
        self.second = block(w, 2 * w)
        self.third = block(2 * w, 4 * w)
        self.x01 = block(3 * w, w)
        self.x11 = block(6 * w, 2 * w)
        self.x02 = block(4 * w, w)
        self.head = nn.Conv2d(w, 1, 1)

    def forward(self, x: Tensor) -> Tensor:
        a = self.first(x)
        b = self.second(F.max_pool2d(a, 2))
        c = self.third(F.max_pool2d(b, 2))
        d = self.x01(torch.cat([a, up(b, a)], 1))
        e = self.x11(torch.cat([b, up(c, b)], 1))
        y: Tensor = self.head(self.x02(torch.cat([a, d, up(e, a)], 1)))
        return y.squeeze(1)


class AtrousDecoder(nn.Module):
    def __init__(self, w: int):
        super().__init__()
        self.low = block(2, w)
        self.encoder = nn.Sequential(
            nn.MaxPool2d(2), block(w, w * 2), nn.MaxPool2d(2), block(w * 2, w * 4)
        )
        self.context = nn.ModuleList(
            [
                nn.Sequential(
                    nn.Conv2d(
                        4 * w, w, 3 if rate else 1, padding=rate, dilation=max(1, rate), bias=False
                    ),
                    nn.BatchNorm2d(w),
                    nn.ReLU(),
                )
                for rate in [0, 2, 4, 6]
            ]
        )
        self.global_pool = nn.Sequential(nn.AdaptiveAvgPool2d(1), nn.Conv2d(w * 4, w, 1), nn.ReLU())
        self.project = nn.Sequential(
            nn.Conv2d(w * 5, w * 2, 1, bias=False), nn.BatchNorm2d(2 * w), nn.ReLU()
        )
        self.decoder = nn.Sequential(block(3 * w, w), nn.Conv2d(w, 1, 1))

    def forward(self, x: Tensor) -> Tensor:
        a = self.low(x)
        b = self.encoder(a)
        features = [layer(b) for layer in self.context]
        features.append(up(self.global_pool(b), b))
        c = self.project(torch.cat(features, 1))
        y: Tensor = self.decoder(torch.cat([a, up(c, a)], 1))
        return y.squeeze(1)


def build(name: str, width: int) -> nn.Module:
    if name == "assam-nested-v3":
        return NestedUNet(width)
    if name == "assam-atrous-v3":
        return AtrousDecoder(width)
    raise ValueError("Unknown architecture")
