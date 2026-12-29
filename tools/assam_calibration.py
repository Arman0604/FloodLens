"""Fetch three geographically separate optional India calibration areas."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
from zipfile import ZipFile

import rasterio
from assam_rtc import ROOT, extract

BASE = "https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/"
OUT = ROOT / "data/raw/phase7"
TILES = ["India_8495295", "India_8739506", "India_1677419"]


def fetch(tile):
    files = {}
    for role in ["S1Weak", "S2IndexLabelWeak"]:
        path = OUT / (tile + "_" + role + ".tif")
        source = BASE + role + "/" + path.name
        if not path.exists():
            with urlopen(source, timeout=90) as stream:
                data = stream.read()
            if data[:2] not in (b"II", b"MM"):
                raise ValueError("Unexpected source")
            path.write_bytes(data)
        with rasterio.open(path) as dataset:
            bounds = list(dataset.bounds)
        files[role] = dict(
            source=source,
            path=path.relative_to(ROOT).as_posix(),
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
    files["rtc"] = extract(tile + "_20160812", extent=bounds, output=OUT)
    return dict(tile=tile, bounds=bounds, **files)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    with ZipFile(ROOT / "data/raw/catalog.zip") as metadata:
        occupied = [json.loads(metadata.read(k))["bbox"] for k in metadata.namelist()]
    with ZipFile(ROOT / "data/sources/catalog.zip") as catalog:
        for tile in TILES:
            item = json.loads(
                catalog.read(f"catalog/sen1floods11_weak_labeled_source/{tile}/{tile}.json")
            )
            assert item["properties"]["country"] == "India" and item["properties"][
                "datetime"
            ].startswith("2016-08-12")
            a = item["bbox"]
            assert not any(
                all(min(a[i + 2], b[i + 2]) - max(a[i], b[i]) > 1e-10 for i in [0, 1])
                for b in occupied
            )
            occupied.append(a)
    with ThreadPoolExecutor(3) as pool:
        result = list(pool.map(fetch, TILES))
    (ROOT / "manifests/assam-calibration.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf8", newline="\n"
    )
