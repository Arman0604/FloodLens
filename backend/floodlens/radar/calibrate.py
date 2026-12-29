"""Offline selection on the pinned India validation split only."""

import json
from contextlib import ExitStack

import numpy as np
import rasterio

from .grid import aligned, grid
from .profile import ASSETS, MANIFESTS, PLAN, approved, local_env, sample_name


def calibrate() -> dict[str, object]:
    # Fixed point tenths avoid drift from repeated floating-point increments.
    levels = np.arange(-450, -49, dtype=np.int32) / 10
    tp = np.zeros(levels.size, dtype=np.int64)
    fp = np.zeros_like(tp)
    count = positive = 0
    inputs = {}
    for tile in PLAN["valid"]:
        radar_name = sample_name(tile)
        label_name = tile + "_LabelHand.tif"
        with ExitStack() as stack:
            stack.enter_context(local_env())
            src = stack.enter_context(rasterio.open(approved(radar_name), driver="GTiff"))
            truth = stack.enter_context(rasterio.open(approved(label_name), driver="GTiff"))
            for name in (radar_name, label_name):
                inputs[name] = ASSETS[name]["sha256"]
            if (
                src.descriptions != ("VV", "VH")
                or src.crs.to_epsg() != 4326
                or src.crs != truth.crs
                or not src.transform.almost_equals(truth.transform)
            ):
                raise ValueError("Validation pair mismatch")
            target = grid((src.bounds.left, src.bounds.bottom, src.bounds.right, src.bounds.top))
            radar = stack.enter_context(aligned(src, target, "radar"))
            labels = stack.enter_context(aligned(truth, target, "label"))
            for win in target.windows():
                vv, vh = radar.read(window=win)
                y = labels.read(1, window=win)
                valid = np.isfinite(vv) & np.isfinite(vh) & np.isin(y, [0, 1])
                water = valid & (y == 1)
                positive += int(water.sum())
                count += int(valid.sum())
                tp += np.searchsorted(np.sort(vh[water]), levels, side="right")
                fp += np.searchsorted(np.sort(vh[valid & ~water]), levels, side="right")
    if not 0 < positive < count:
        raise ValueError("Both labelled classes required")
    iou = tp / (positive + fp)
    best = int(iou.argmax())
    return {
        "id": "assam-vh-v1",
        "band": "VH",
        "direction": "<=",
        "threshold_db": float(levels[best]),
        "selection": "Highest water IoU, lowest threshold on ties, -45 to -5 dB in 0.1 dB steps",
        "validation": PLAN["valid"],
        "inputs": inputs,
        "labelled_cells": count,
        "positive_cells": positive,
        "true_positive": int(tp[best]),
        "false_positive": int(fp[best]),
        "selection_iou": float(iou[best]),
        "grid": "EPSG:32646, 10 m, bilinear dB, nearest labels",
    }


if __name__ == "__main__":
    result = calibrate()
    (MANIFESTS / "vh-baseline.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf8", newline="\n"
    )
    print(result)
