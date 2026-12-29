"""Offline preparation of India-only annual references and weak training pairs."""

import json
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import numpy as np
import rasterio

from ..db import ROOT
from ..prepare import checksum
from .dual import score
from .grid import Grid, aligned, grid
from .profile import MANIFESTS, PLAN, RAW, approved, local_env

EXTRA = RAW / "phase51"
SOURCES = ROOT / "data/sources"
JRC = "https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GSWE/YearlyClassification/"
WEAK = "https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/S2IndexLabelWeak/"


def fetch(folder: Path, url: str) -> Path:
    path = folder / url.split("/")[-1]
    if not path.exists():
        with urlopen(url, timeout=180) as stream:
            data = stream.read()
        if data[:2] not in (b"II", b"MM"):
            raise ValueError("Expected TIFF")
        path.write_bytes(data)
    return path


def asset(path: Path, url: str) -> dict[str, Any]:
    return dict(
        path=path.relative_to(ROOT).as_posix(),
        sha256=checksum(path),
        bytes=path.stat().st_size,
        source=url,
    )


def annual(year: int, target: Grid) -> tuple[Any, dict[str, Any]]:
    version, sep = ("VER5-0", "_") if year == 2021 else ("VER4-0", "-")
    name = f"yearlyClassification{year}"
    url = f"{JRC}{version}/tiles/{name}/{name}{sep}0000200000-0001080000.tif"
    path = fetch(SOURCES, url)
    with rasterio.open(path) as src, aligned(src, target, "reference") as vrt:
        classes = vrt.read(1)
        if not np.isin(classes, [0, 1, 2, 3]).all() or not classes.any():
            raise ValueError("Unexpected JRC coverage")
        return classes, asset(path, url)


def supplement(classes: Any, first: Any, second: Any, threshold: float) -> Any:
    # A matching pair can describe previous water, never permanent water.
    missing = (classes == 0) & np.isfinite(first) & np.isfinite(second)
    wet = (first <= threshold) & (second <= threshold)
    dry = (first > threshold) & (second > threshold)
    result = classes.copy()
    result[missing & wet] = 5
    result[missing & dry] = 4
    return result


def references() -> None:
    target = grid(tuple(PLAN["road_probe"]["bounds"]))
    rtc = json.loads((MANIFESTS / "assam-rtc.json").read_bytes())
    model = json.loads((MANIFESTS / "dual-baseline.json").read_bytes())["gamma0"]
    sources = {}
    values = {}
    records = []
    for y in range(2011, 2022):
        values[y], sources[y] = annual(y, target)
    for year in range(2016, 2023):
        classes = np.zeros((target.height, target.width), dtype="uint8")
        origin = np.zeros_like(classes)
        years = list(range(year - 1, year - 6, -1))
        for y in years:
            keep = (classes == 0) & (values[y] > 0)
            origin[keep] = y - 2000
            classes[keep] = values[y][keep]
        priors = [r for r in rtc if f"/Prior_{year}" in r["path"]]
        for use_prior in [False, True] if priors else [False]:
            if use_prior:
                signals = []
                for r in priors:
                    path = ROOT / r["path"]
                    if checksum(path) != r["sha256"] or not r["source_date"] < f"{year}-03-01":
                        raise ValueError("Prior observation mismatch")
                    with rasterio.open(path) as src, aligned(src, target, "radar") as radar:
                        signals.append(score(radar.read()))
                if len(signals) != 2 or len({r["source_date"] for r in priors}) != 2:
                    raise ValueError("Two distinct pre-event dates required")
                classes = supplement(classes, signals[0], signals[1], model["threshold_db"])
                origin[classes >= 4] = 100
            name = f"Assam_{year}" + ("_prior" if use_prior else "") + ".tif"
            path = EXTRA / name
            with rasterio.open(
                path,
                "w",
                driver="GTiff",
                **target.options(),
                count=2,
                dtype="uint8",
                nodata=0,
                compress="deflate",
            ) as out:
                out.descriptions = ("Reference class", "JRC year minus 2000 or 100 for prior radar")
                out.write(classes, 1)
                out.write(origin, 2)
            records.append(
                dict(
                    **asset(path, JRC),
                    year=year,
                    years=years,
                    rights="EC JRC / Google, Copernicus; modified Sentinel-1 data where listed",
                    priors=[r["source_date"] for r in priors] if use_prior else [],
                    model=model if use_prior else None,
                )
            )
    write("assam-reference", dict(annual=sources, products=records))


def weak_pairs() -> None:
    pairs = []
    holdout = set(json.loads((MANIFESTS / "india-test.json").read_bytes())["holdout"])
    for tile in PLAN["imagery_only"]:
        if tile in holdout or tile in PLAN["valid"] or not tile.startswith("India_"):
            raise ValueError("Reserved or non-India tile")
        name = tile + "_S2IndexLabelWeak.tif"
        path = SOURCES / name
        label = EXTRA / name
        if not label.exists() and path.is_file():
            label.write_bytes(path.read_bytes())
        label = fetch(EXTRA, WEAK + name)
        radar = approved(tile + "_S1Weak.tif")
        with rasterio.open(radar) as src, rasterio.open(label) as truth:
            if (
                src.crs != truth.crs
                or src.shape != truth.shape
                or not src.transform.almost_equals(truth.transform)
                or truth.count != 1
            ):
                raise ValueError("Unaligned training pair")
            y = truth.read(1)
            if not np.isin(y, [-1, 0, 1]).all():
                raise ValueError("Unexpected label encoding")
            ok = (y >= 0) & np.isfinite(np.ma.filled(src.read(masked=True), np.nan)).all(axis=0)
            pairs.append(
                dict(
                    tile=tile,
                    radar=radar.relative_to(ROOT).as_posix(),
                    radar_sha256=checksum(radar),
                    label=asset(label, WEAK + name),
                    usable=int(ok.sum()),
                    water=int((ok & (y == 1)).sum()),
                )
            )
    write(
        "assam-weak-train",
        dict(
            split="optional_weak_train",
            event="India",
            ignore=-1,
            rights="Sen1Floods11, local use only",
            pairs=pairs,
        ),
    )


def write(name: str, obj: Any) -> None:
    (MANIFESTS / (name + ".json")).write_text(
        json.dumps(obj, indent=2) + "\n", encoding="utf8", newline="\n"
    )


if __name__ == "__main__":
    EXTRA.mkdir(exist_ok=True)
    SOURCES.mkdir(exist_ok=True)
    with local_env():
        weak_pairs()
        references()
