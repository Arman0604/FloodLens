"""Create a local India-only working set from the pinned, unmodified downloads."""

import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

import rasterio
from rasterio.windows import Window, from_bounds

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ROOT / "manifests"
RAW = ROOT / "data/raw"


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def subset(source, dest, plan, test):
    name = source.name
    if name.endswith(".csv"):
        part = name.split("_")[1]
        ids = test["holdout"] if part == "test" else plan[part]
        with source.open(newline="") as f:
            rows = list(csv.reader(f))
        chosen = [row for row in rows if row[0].split("_S1Hand")[0] in ids]
        if part == "test" and len(chosen) != sum(
            row[0].startswith("India_") for row in rows
        ):
            raise ValueError("Missing India test tiles")
        with dest.open("w", newline="") as f:
            csv.writer(f, lineterminator="\n").writerows(chosen)
    elif name == "catalog.zip":
        with ZipFile(source) as catalog, ZipFile(dest, "w") as out:
            for tile in (
                plan["train"] + plan["valid"] + plan["imagery_only"] + test["holdout"]
            ):
                kind = "weak" if tile in plan["imagery_only"] else "hand"
                key = f"catalog/sen1floods11_{kind}_labeled_source/{tile}/{tile}.json"
                content = catalog.read(key)
                if json.loads(content)["properties"]["country"] != "India":
                    raise ValueError("Non-India source record")
                out.writestr(ZipInfo(key), content)
    elif name.endswith(".geojson"):
        meta = json.loads(source.read_bytes())
        meta["features"] = [
            f for f in meta["features"] if f["properties"]["ISO_CC"] == "IND"
        ]
        dest.write_bytes(json.dumps(meta, sort_keys=True).encode())
    elif name.startswith("yearlyClassification2015-"):
        # Crop at native pixel boundaries. The rectangle covers the six active radar chips.
        with rasterio.open(source) as src:
            window = from_bounds(92.62, 26.25, 92.96, 26.73, transform=src.transform)
            win = Window(
                round(window.col_off),
                round(window.row_off),
                round(window.width),
                round(window.height),
            )
            with rasterio.open(
                dest,
                "w",
                driver="GTiff",
                width=win.width,
                height=win.height,
                count=1,
                dtype=src.dtypes[0],
                crs=src.crs,
                nodata=0,
                transform=src.window_transform(win),
                compress="deflate",
            ) as out:
                out.write(src.read(1, window=win), 1)
    else:
        raise ValueError(f"Unrecognised shared input: {name}")


def main():
    plan = json.loads((MANIFESTS / "india.json").read_bytes())
    test = json.loads((MANIFESTS / "india-test.json").read_bytes())
    sources = json.loads((MANIFESTS / "sources.json").read_bytes())
    if plan["event"] != "India" or test["event"] != "India":
        raise ValueError("Expected Indian development and test inputs")
    RAW.mkdir(exist_ok=True, parents=True)
    items = []
    with TemporaryDirectory(dir=RAW.parent) as folder:
        for item in sources:
            source = ROOT / item["path"]
            if sha(source) != item["sha256"]:
                raise ValueError(f"Original input changed: {source.name}")
            if source.parent == RAW:
                items.append(item)
                continue
            dest = Path(folder) / (
                plan["reference"] if source.suffix == ".tif" else source.name
            )
            subset(source, dest, plan, test)
            items.append(
                {
                    **item,
                    "path": "data/raw/" + dest.name,
                    "bytes": dest.stat().st_size,
                    "sha256": sha(dest),
                    "derived_from": item["path"],
                }
            )
        index = MANIFESTS / "assets.json"
        if index.exists() and json.loads(index.read_bytes()) != items:
            raise ValueError("Working set differs from the pinned India inputs")
        for path in Path(folder).iterdir():
            path.replace(RAW / path.name)
        if not index.exists():
            index.write_text(json.dumps(items, indent=2) + "\n", encoding="utf8")
    print(f"Ready: {len(items)} Indian inputs, {sum(a['bytes'] for a in items)} bytes")


if __name__ == "__main__":
    main()
