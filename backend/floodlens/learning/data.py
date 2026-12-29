"""Chip-level partition guard and metric training pairs. The held-out labels stay closed."""

import json
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import numpy as np
import rasterio

from ..db import ROOT
from ..prepare import checksum
from ..radar.grid import aligned, grid
from ..radar.profile import MANIFESTS, PLAN, approved, local_env

CONFIG = json.loads((MANIFESTS / "assam-training.json").read_bytes())
WEAK = json.loads((MANIFESTS / "assam-weak-train.json").read_bytes())
RTC = json.loads((MANIFESTS / "assam-rtc.json").read_bytes())


@dataclass
class Pair:
    tile: str
    profile: str
    raw: Any
    label: Any
    inputs: dict[str, str]


def verify_splits() -> None:
    held = json.loads((MANIFESTS / "india-test.json").read_bytes())["holdout"]
    if (
        CONFIG["train"] + CONFIG["development"] != ["India_773682", "India_285297"]
        or set(CONFIG["train"] + CONFIG["development"]) != set(PLAN["train"])
        or CONFIG["validation"] != PLAN["valid"]
        or CONFIG["weak_train"] != PLAN["imagery_only"]
        or CONFIG["classes"] != {"ignore": -1, "non_water": 0, "water": 1}
        or WEAK["ignore"] != -1
        or WEAK["split"] != "optional_weak_train"
    ):
        raise ValueError("Unexpected India training contract")
    keys = (
        CONFIG["train"] + CONFIG["development"] + CONFIG["validation"] + CONFIG["weak_train"] + held
    )
    boxes = {}
    with ZipFile(approved("catalog.zip")) as catalog:
        for tile in keys:
            kind = "weak" if tile in CONFIG["weak_train"] else "hand"
            item = json.loads(
                catalog.read(f"catalog/sen1floods11_{kind}_labeled_source/{tile}/{tile}.json")
            )
            if item["id"] != tile or item["properties"]["country"] != "India" or tile in boxes:
                raise ValueError("Invalid India split")
            boxes[tile] = item["bbox"]
    for a, b in combinations(boxes.values(), 2):
        if all(min(a[k + 2], b[k + 2]) - max(a[k], b[k]) > 1e-10 for k in (0, 1)):
            raise ValueError("Overlapping footprints")


def verified(entry: dict[str, Any]) -> Path:
    path = ROOT / str(entry["path"])
    if checksum(path) != entry["sha256"]:
        raise ValueError("Training input checksum mismatch")
    return path


def pair(tile: str, profile: str) -> Pair:
    if tile not in CONFIG["train"] + CONFIG["validation"] + CONFIG["weak_train"]:
        raise ValueError("Outside training and validation splits")
    weak = tile in CONFIG["weak_train"]
    if weak:
        entry = next(e for e in WEAK["pairs"] if e["tile"] == tile)
        label = verified(entry["label"])
    else:
        label = approved(tile + "_LabelHand.tif")
    if profile == "sigma0":
        radar = approved(tile + ("_S1Weak.tif" if weak else "_S1Hand.tif"))
    elif profile == "gamma0" and not weak:
        prefix = "Train" if tile in CONFIG["train"] else "Validation"
        radar = verified(
            next(e for e in RTC if e["path"].endswith("/" + prefix + "_20160812_RTC.tif"))
        )
    else:
        raise ValueError("Unverified training radiometry")
    return read_pair(tile, profile, label, radar)


def read_pair(
    tile: str, profile: str, label: Path, radar: Path, *, allow_single_class: bool = False
) -> Pair:
    with local_env(), rasterio.open(label) as truth, rasterio.open(radar) as src:
        if (
            src.descriptions != ("VV", "VH")
            or truth.count != 1
            or truth.crs.to_epsg() != 4326
            or not np.isin(truth.read(1), list(CONFIG["classes"].values())).all()
        ):
            raise ValueError("Unexpected band order or labels")
        if profile == "sigma0" and (
            src.shape != truth.shape
            or src.crs != truth.crs
            or not src.transform.almost_equals(truth.transform)
        ):
            raise ValueError("Misaligned radar and labels")
        b = truth.bounds
        target = grid((b.left, b.bottom, b.right, b.top))
        with aligned(src, target, "radar") as x, aligned(truth, target, "label") as y:
            raw = x.read()
            labels = y.read(1).astype("int8")
    labels[~np.isfinite(raw).all(axis=0)] = -1
    if not (labels >= 0).any():
        raise ValueError("No labelled radar cells")
    if not allow_single_class and (not (labels == 1).any() or not (labels == 0).any()):
        raise ValueError("Need both labelled classes")
    return Pair(tile, profile, raw, labels, {p.name: checksum(p) for p in (radar, label)})


def load_pairs() -> tuple[list[Pair], list[Pair]]:
    verify_splits()
    train = [pair(t, p) for t in CONFIG["train"] for p in ("sigma0", "gamma0")]
    train.extend(pair(t, "sigma0") for t in CONFIG["weak_train"])
    val = [pair(t, p) for t in CONFIG["validation"] for p in ("sigma0", "gamma0")]
    return train, val


def statistics(train: list[Pair]) -> dict[str, Any]:
    if any(p.tile not in CONFIG["train"] + CONFIG["weak_train"] for p in train):
        raise ValueError("Statistics require training tiles only")
    stats = {}
    for profile in ("sigma0", "gamma0"):
        pixels = np.concatenate(
            [p.raw[:, p.label >= 0] for p in train if p.profile == profile], axis=1
        )
        stats[profile] = {
            "mean": pixels.mean(1, dtype=np.float64).tolist(),
            "std": pixels.std(1, dtype=np.float64).tolist(),
            "cells": pixels.shape[1],
        }
    return stats
