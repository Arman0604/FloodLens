"""Two-channel U-Nets and the common label-free prediction path."""

from collections.abc import Callable
from typing import Any

import numpy as np
import torch
from torch import Tensor, nn
from torch.nn import functional as F


def block(inputs: int, width: int) -> nn.Sequential:
    return nn.Sequential(
        nn.Conv2d(inputs, width, 3, padding=1, bias=False),
        nn.BatchNorm2d(width),
        nn.ReLU(),
        nn.Conv2d(width, width, 3, padding=1, bias=False),
        nn.BatchNorm2d(width),
        nn.ReLU(),
    )


class UNet(nn.Module):
    def __init__(self, width: int):
        super().__init__()
        self.first = block(2, width)
        self.second = block(width, width * 2)
        self.middle = block(width * 2, width * 4)
        self.decode2 = block(width * 6, width * 2)
        self.decode1 = block(width * 3, width)
        self.out = nn.Conv2d(width, 1, 1)

    def forward(self, x: Tensor) -> Tensor:
        a = self.first(x)
        b = self.second(F.max_pool2d(a, 2))
        mid = self.middle(F.max_pool2d(b, 2))
        d = self.decode2(
            torch.cat(
                [F.interpolate(mid, size=b.shape[-2:], mode="bilinear", align_corners=False), b], 1
            )
        )
        logits: Tensor = self.out(
            self.decode1(
                torch.cat(
                    [F.interpolate(d, size=a.shape[-2:], mode="bilinear", align_corners=False), a],
                    1,
                )
            )
        ).squeeze(1)
        return logits


def normalize(raw: Any, stats: dict[str, Any]) -> Any:
    valid = np.isfinite(raw).all(axis=0)
    mean = np.asarray(stats["mean"], dtype="float32")[:, None, None]
    std = np.asarray(stats["std"], dtype="float32")[:, None, None]
    x = np.clip((raw - mean) / std, -6.0, 6.0)
    x[:, ~valid] = 0.0
    return x


@torch.inference_mode()
def predict(
    model: nn.Module,
    raw: Any,
    stats: dict[str, Any],
    patch: int,
    stride: int,
    tick: Callable[[float], None] | None = None,
) -> Any:
    """Predict over the requested grid, ignoring invalid centres even after blending."""
    if raw.ndim != 3 or raw.shape[0] != 2 or not 0 < stride < patch:
        raise ValueError("Expected VV/VH and overlapping windows")
    model.eval()
    _, height, width = raw.shape
    valid = np.isfinite(raw).all(axis=0)
    margin = (patch - stride) // 2
    rows = max(1, (height + stride - 1) // stride)
    cols = max(1, (width + stride - 1) // stride)
    out_h, out_w = (rows - 1) * stride + patch, (cols - 1) * stride + patch
    padding = ((margin, out_h - height - margin), (margin, out_w - width - margin))
    x = np.pad(normalize(raw, stats), ((0, 0), *padding), mode="edge")
    keep = np.pad(valid, padding)
    taper = np.hanning(patch + 2)[1:-1].astype("float32")
    kernel = np.outer(taper, taper)
    total = np.zeros((out_h, out_w), dtype="float32")
    weight = np.zeros_like(total)
    for i in range(rows):
        y = i * stride
        for j in range(cols):
            left = j * stride
            region = np.s_[y : y + patch, left : left + patch]
            if not keep[region].any():
                continue
            tile = np.ascontiguousarray(x[:, y : y + patch, left : left + patch])
            values = torch.sigmoid(model(torch.from_numpy(tile[None])))[0].numpy()
            total[region] += values * kernel
            weight[region] += kernel
        if tick:
            tick((i + 1) / rows)
    result = np.full_like(total, np.nan)
    np.divide(total, weight, out=result, where=weight > 0)
    result = result[margin : margin + height, margin : margin + width]
    result[~valid] = np.nan
    if not np.isfinite(result[valid]).all():
        raise ValueError("Incomplete model prediction")
    return result
