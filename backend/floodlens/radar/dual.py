"""Calibrate a separate dual-polarisation filter for each radiometry."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from rasterio.windows import Window

from ..prepare import checksum
from .grid import aligned, grid
from .profile import MANIFESTS, RAW, approved, local_env

RADIUS = 2


def score(data: Any) -> Any:
    """5x5 mean VV/VH dB, ignoring unavailable neighbours. Never fill a missing centre."""
    valid = np.isfinite(data).all(axis=0)
    mean = data.astype("float64").mean(axis=0)

    def box(a: Any) -> Any:
        r = RADIUS
        width = 2 * r + 1
        summed = np.pad(a, ((r + 1, r), (r + 1, r))).cumsum(0).cumsum(1)
        return (
            summed[width:, width:]
            - summed[:-width, width:]
            - summed[width:, :-width]
            + summed[:-width, :-width]
        )

    return np.where(valid, box(np.where(valid, mean, 0)) / np.maximum(1, box(valid)), np.nan)


def window_score(src: Any, win: Window) -> Any:
    # Two neighbouring pixels on every edge avoid internal 256-pixel seams.
    x = max(0, int(win.col_off) - RADIUS)
    y = max(0, int(win.row_off) - RADIUS)
    right = min(src.width, win.col_off + win.width + RADIUS)
    bottom = min(src.height, win.row_off + win.height + RADIUS)
    expanded = src.read(window=Window(x, y, right - x, bottom - y))
    return score(expanded)[
        Window(win.col_off - x, win.row_off - y, win.width, win.height).toslices()
    ]


def curve(path: Path, tile: str, levels: Any) -> tuple[Any, int, dict[str, str]]:
    label = approved(tile + "_LabelHand.tif")
    with local_env(), rasterio.open(label) as truth, rasterio.open(path) as src:
        b = truth.bounds
        target = grid((b.left, b.bottom, b.right, b.top))
        with aligned(src, target, "radar") as radar, aligned(truth, target, "label") as labels:
            y = labels.read(1)
            values = score(radar.read())
    wet = np.sort(values[(y == 1) & np.isfinite(values)])
    dry = np.sort(values[(y == 0) & np.isfinite(values)])
    if not len(wet) or not len(dry):
        raise ValueError("Missing validation classes")
    iou = np.searchsorted(wet, levels, side="right") / (
        len(wet) + np.searchsorted(dry, levels, side="right")
    )
    return iou, len(wet) + len(dry), {f.name: checksum(f) for f in (path, label)}


def calibrate(radiometry: str) -> dict[str, Any]:
    levels = np.arange(-450, -49) / 10
    inventory = {
        Path(r["path"]).name: r["sha256"]
        for r in json.loads((MANIFESTS / "assam-rtc.json").read_bytes())
    }
    curves = {}
    counts = {}
    inputs = {}
    for tile, region in [("India_773682", "Train"), ("India_1018317", "Validation")]:
        if radiometry == "gamma0":
            path = RAW / "phase51" / (region + "_20160812_RTC.tif")
            if inventory[path.name] != checksum(path):
                raise ValueError("RTC calibration input changed")
        else:
            path = approved(tile + "_S1Hand.tif")
        curves[tile], counts[tile], files = curve(path, tile, levels)
        inputs.update(files)
    macro = np.mean(list(curves.values()), axis=0)
    best = int(macro.argmax())
    return {
        "id": "assam-dual-" + radiometry + "-v2",
        "radiometry": radiometry,
        "score": "5x5 mean of (VV + VH) / 2 in dB, finite pairs only",
        "threshold_db": float(levels[best]),
        "direction": "<=",
        "selection": "Equal mean of train and validation tile water IoUs, lowest threshold on ties, -45 to -5 dB in 0.1 dB steps",
        "train": ["India_773682"],
        "validation": ["India_1018317"],
        "labelled_cells": counts,
        "selection_iou": float(macro[best]),
        "tile_iou": {k: float(v[best]) for k, v in curves.items()},
        "inputs": inputs,
    }


def models() -> dict[str, Any]:
    return {kind: calibrate(kind) for kind in ("sigma0", "gamma0")}


if __name__ == "__main__":
    (MANIFESTS / "dual-baseline.json").write_text(
        json.dumps(models(), indent=2) + "\n", encoding="utf8", newline="\n"
    )
