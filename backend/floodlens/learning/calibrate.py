"""Freeze inference thresholds on four separate validation areas without refitting weights."""

import json
from collections.abc import Callable
from typing import Any
from zipfile import ZipFile

import numpy as np
import rasterio
from torch import set_num_threads

from ..radar.profile import MANIFESTS, approved
from .data import CONFIG, Pair, pair, read_pair, verified, verify_splits
from .registry import RUN, infer


def extra_validation() -> list[Pair]:
    verify_splits()
    with ZipFile(approved("catalog.zip")) as archive:
        boxes = [json.loads(archive.read(p))["bbox"] for p in archive.namelist()]
    result = []
    entries = json.loads((MANIFESTS / "assam-calibration.json").read_bytes())
    for entry in entries:
        tile = entry["tile"]
        bounds = entry["bounds"]
        if not tile.startswith("India_") or any(
            all(min(bounds[k + 2], b[k + 2]) - max(bounds[k], b[k]) > 1e-10 for k in (0, 1))
            for b in boxes
        ):
            raise ValueError("Calibration footprints must be disjoint from all existing splits")
        boxes.append(bounds)
        label = verified(entry["S2IndexLabelWeak"])
        with rasterio.open(label) as src:
            if not np.allclose(list(src.bounds), bounds, atol=1e-10, rtol=0):
                raise ValueError("Unexpected calibration label extent")
        for profile, key in [("sigma0", "S1Weak"), ("gamma0", "rtc")]:
            result.append(read_pair(tile, profile, label, verified(entry[key])))
    return result


def choose(name: str, items: list[Pair]) -> dict[str, Any]:
    return threshold_curve(
        items, lambda item: infer(name, item.profile, item.raw, lambda _: None, calibrating=True)
    )


def threshold_curve(
    items: list[Pair], predict_item: Callable[[Pair], Any], *, pooled: bool = False
) -> dict[str, Any]:
    levels = np.arange(1, 20, dtype="float32") / 20
    curves = {}
    support = {}
    intersections = np.zeros(len(levels), dtype=np.int64)
    unions = np.zeros_like(intersections)
    for item in items:
        p = predict_item(item)
        valid = (item.label >= 0) & np.isfinite(p)
        wet = np.sort(p[valid & (item.label == 1)])
        dry = np.sort(p[valid & (item.label == 0)])
        if not pooled and (len(wet) == 0 or len(dry) == 0):
            raise ValueError("Validation pair must include both classes")
        tp = len(wet) - np.searchsorted(wet, levels)
        fp = len(dry) - np.searchsorted(dry, levels)
        union = len(wet) + fp
        intersections += tp
        unions += union
        curves[item.tile] = np.divide(tp, union, out=np.full(len(levels), np.nan), where=union > 0)
        support[item.tile] = dict(water=len(wet), labelled=len(wet) + len(dry))
    scores = intersections / unions if pooled else np.mean(list(curves.values()), axis=0)
    best = max(range(len(scores)), key=lambda i: (scores[i], -abs(i - 9)))
    return dict(
        threshold=(best + 1) / 20,
        **{"pooled_iou" if pooled else "macro_iou": float(scores[best])},
        tile_iou={k: float(v[best]) if np.isfinite(v[best]) else None for k, v in curves.items()},
        support=support,
    )


def calibrate() -> None:
    set_num_threads(CONFIG["threads"])
    items = extra_validation()
    items.extend(pair(t, p) for t in CONFIG["validation"] for p in ("sigma0", "gamma0"))
    run = json.loads(RUN.read_bytes())
    for name, spec in run["models"].items():
        spec["calibration"] = {
            k: choose(name, [p for p in items if p.profile == k]) for k in ("sigma0", "gamma0")
        }
        print(
            name,
            [(k, v["threshold"], v["macro_iou"]) for k, v in spec["calibration"].items()],
            flush=True,
        )
    run["operating_policy"] = "assam-macro-v2"
    run["decision_rule"] = (
        "Maximum unweighted average of one hand and three weak validation tile IoUs per radiometry. Thresholds 0.05 through 0.95 by 0.05, closest to 0.5 on ties."
    )
    run["calibration_inputs"] = {k: v for item in items for k, v in item.inputs.items()}
    RUN.write_text(json.dumps(run, indent=2) + "\n", encoding="utf8", newline="\n")


if __name__ == "__main__":
    calibrate()
