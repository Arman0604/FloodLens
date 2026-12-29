"""Pinned Sen1Floods11 India partitions. Downloads stay outside the app working set."""

import csv
import json
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from typing import Any
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
import rasterio

from ..db import ROOT
from ..prepare import checksum
from ..radar.profile import MANIFESTS
from .data import Pair, read_pair, verified

BASE = "https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/"
DEV = "India_285297"
SOURCES = {Path(e["path"]).name: e for e in json.loads((MANIFESTS / "sources.json").read_bytes())}


def partitions() -> dict[str, list[str]]:
    split = {}
    boxes = {}
    with ZipFile(verified(SOURCES["catalog.zip"])) as z:
        for key, count in (("train", 40), ("valid", 14), ("test", 14)):
            with verified(SOURCES[f"flood_{key}_data.csv"]).open(newline="") as f:
                tiles = [
                    r[0].removesuffix("_S1Hand.tif")
                    for r in csv.reader(f)
                    if r and r[0].startswith("India_")
                ]
            if len(tiles) != count:
                raise ValueError("Unexpected India split size")
            for t in tiles:
                item = json.loads(z.read(f"catalog/sen1floods11_hand_labeled_source/{t}/{t}.json"))
                if t in boxes or item["id"] != t or item["properties"]["country"] != "India":
                    raise ValueError("Duplicate or invalid India tile")
                boxes[t] = item["bbox"]
            split[key] = tiles
    split["train"].remove(DEV)
    if split["test"] != json.loads((MANIFESTS / "india-test.json").read_bytes())["holdout"]:
        raise ValueError("Unexpected test partition")
    for a, b in combinations(boxes.values(), 2):
        if all(min(a[k + 2], b[k + 2]) - max(a[k], b[k]) > 1e-10 for k in (0, 1)):
            raise ValueError("Overlapping hand-labelled areas")
    return split


def download(task: tuple[str, str]) -> dict[str, Any]:
    part, tile = task
    dest = ROOT / "data/local/india-v3" / part
    dest.mkdir(exist_ok=True, parents=True)
    entry: dict[str, Any] = dict(tile=tile, split=part)
    for role in ["S1Hand", "LabelHand"]:
        path = dest / f"{tile}_{role}.tif"
        url = BASE + role + "/" + path.name
        if not path.is_file():
            for attempt in range(4):
                try:
                    with urlopen(url, timeout=60) as response:
                        raw = response.read()
                    if raw[:2] not in (b"II", b"MM"):
                        raise ValueError("Invalid TIFF response")
                    temp = path.with_suffix(".tmp")
                    temp.write_bytes(raw)
                    with rasterio.open(temp) as ds:
                        ds.read()
                    temp.replace(path)
                    break
                except OSError:
                    if attempt == 3:
                        raise
                    time.sleep(2**attempt)
        with rasterio.open(path) as ds:
            if ds.shape != (512, 512) or ds.crs is None or ds.crs.to_epsg() != 4326:
                raise ValueError("Unexpected image")
            if role == "LabelHand":
                y = ds.read(1)
                entry.update(water=int((y == 1).sum()), labelled=int((y >= 0).sum()))
        entry[role] = dict(
            path=path.relative_to(ROOT).as_posix(), source=url, sha256=checksum(path)
        )
    print(part, tile, entry["water"], entry["labelled"], flush=True)
    return entry


def fetch(*, test: bool = False) -> None:
    groups = partitions()
    path = MANIFESTS / ("india-v3-test-inputs.json" if test else "india-v3-inputs.json")
    tasks = [(part, t) for part in (["test"] if test else ["train", "valid"]) for t in groups[part]]
    with ThreadPoolExecutor(5) as pool:
        items = list(pool.map(download, tasks))
    if path.exists() and json.loads(path.read_bytes()) != items:
        raise ValueError("Files differ from pinned source hashes")
    path.write_text(json.dumps(items, indent=2) + "\n", encoding="utf8", newline="\n")


def samples(part: str) -> list[Pair]:
    path = MANIFESTS / ("india-v3-test-inputs.json" if part == "test" else "india-v3-inputs.json")
    entries = [e for e in json.loads(path.read_bytes()) if e["split"] == part]
    if [e["tile"] for e in entries] != partitions()[part]:
        raise ValueError("Partition changed")
    result = []
    with ZipFile(verified(SOURCES["catalog.zip"])) as z:
        for e in entries:
            t = e["tile"]
            bounds = json.loads(z.read(f"catalog/sen1floods11_hand_labeled_source/{t}/{t}.json"))[
                "bbox"
            ]
            label, radar = verified(e["LabelHand"]), verified(e["S1Hand"])
            with rasterio.open(label) as src:
                if not np.allclose(src.bounds, bounds, rtol=0, atol=1e-9):
                    raise ValueError("Unexpected tile footprint")
            result.append(read_pair(t, "sigma0", label, radar, allow_single_class=True))
    return result


if __name__ == "__main__":
    fetch()
