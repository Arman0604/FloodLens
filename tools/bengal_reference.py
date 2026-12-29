"""Build a consensus reference for Canning from the two pre-Amphan acquisitions."""

import sys
from pathlib import Path
import json
from tempfile import TemporaryDirectory
import numpy as np
import rasterio

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from floodlens.radar.dual import score
from floodlens.prepare import checksum


def build():
    manifest = ROOT / "manifests"
    model = json.loads((manifest / "dual-baseline.json").read_bytes())["gamma0"]
    tiles = json.loads((manifest / "bengal-rtc.json").read_bytes())[:2]
    if [t["source_date"] for t in tiles] != ["2020-05-07", "2020-05-19"]:
        raise ValueError("Unexpected pre-event dates")
    signals = []
    for item in tiles:
        path = ROOT / item["path"]
        if checksum(path) != item["sha256"]:
            raise ValueError("Source checksum mismatch")
        with rasterio.open(path) as src:
            if (
                src.crs.to_epsg() != 32645
                or src.descriptions != ("VV", "VH")
                or src.units != ("dB", "dB")
            ):
                raise ValueError("Expected VV and VH in dB on zone 45N")
            if signals and (src.transform != profile["transform"] or src.shape != signals[0].shape):
                raise ValueError("The two pre-event grids must match")
            profile = src.profile.copy()
            signals.append(score(src.read()))
    a, b = signals
    valid = np.isfinite(a) & np.isfinite(b)
    threshold = model["threshold_db"]
    ref = np.where(
        valid & (np.maximum(a, b) <= threshold),
        5,
        np.where(valid & (np.minimum(a, b) > threshold), 4, 0),
    ).astype("uint8")
    target = ROOT / "data/raw/phase51/Bengal_2020_prior.tif"
    profile.update(dtype="uint8", nodata=0, count=2)
    with TemporaryDirectory(dir=target.parent) as tmp:
        temp = Path(tmp) / target.name
        with rasterio.open(temp, "w", **profile) as dst:
            dst.write(ref, 1)
            dst.write(np.where(ref, 100, 0).astype("uint8"), 2)
        expected = json.loads((manifest / "bengal-reference.json").read_bytes())["products"][0]
        if model != expected["model"] or checksum(temp) != expected["sha256"]:
            raise ValueError("Reference differs from the pinned study version")
        if not target.exists():
            temp.replace(target)
        elif checksum(target) != expected["sha256"]:
            raise ValueError("The saved reference differs from the expected raster")
    print("Verified pre-event reference", np.unique(ref, return_counts=True))


if __name__ == "__main__":
    build()
