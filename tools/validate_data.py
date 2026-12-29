"""Validate the local Phase 0 replay without network access."""

import csv
import gzip
import xml.etree.ElementTree as ET
import hashlib
import json
from itertools import combinations
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import rasterio
from rasterio.vrt import WarpedVRT


from road_probe import check_access

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"


def read_json(path):
    return json.loads(path.read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_assets():
    assets = read_json(ROOT / "manifests/assets.json")
    for asset in assets:
        path = ROOT / asset["path"]
        require(path.is_file(), f"Missing input: {path.name}")
        require(path.stat().st_size == asset["bytes"], f"Size mismatch: {path.name}")
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        require(digest == asset["sha256"], f"Checksum mismatch: {path.name}")
    names = {Path(item["path"]).name for item in assets}
    require(
        names == {p.name for p in RAW.iterdir() if p.is_file()},
        "Unexpected or missing raw inputs",
    )
    return names


def footprint(catalog, tile, date, weak=False):
    kind = "weak" if weak else "hand"
    key = f"catalog/sen1floods11_{kind}_labeled_source/{tile}/{tile}.json"
    item = json.loads(catalog.read(key))
    require(
        item["id"] == tile
        and item["properties"]["datetime"][:10] == date
        and item["properties"]["country"] == "India",
        f"Event mismatch: {tile}",
    )
    w, s, e, n = item["bbox"]
    require(
        92.2 < w < e < 94.5 and 25.5 < s < n < 27.6, f"Outside the Assam sample: {tile}"
    )
    return item["bbox"]


def check_splits(dev, final, catalog):
    events = read_json(RAW / "Sen1Floods11_Metadata.geojson")["features"]
    require(
        len(events) == 1 and events[0]["properties"]["ISO_CC"] == "IND",
        "Expected India metadata only",
    )
    dates = {
        f["properties"]["location"]: f["properties"]["s1_date"].replace("/", "-")
        for f in events
    }
    require(
        dev["event"] == final["event"] == "India" and final["mode"] == "metadata_only",
        "Holdout must be the reserved India spatial subset",
    )
    boxes = {}
    for split, plan in [("train", dev), ("valid", dev), ("holdout", final)]:
        require(plan["s1_date"] == dates[plan["event"]], "Incorrect acquisition date")
        name = "test" if split == "holdout" else split
        with (RAW / f"flood_{name}_data.csv").open(newline="") as source:
            published = {tuple(row) for row in csv.reader(source)}
        tiles = plan[split]
        require(
            tiles and len(set(tiles)) == len(tiles), f"Empty or duplicate {split} tiles"
        )
        require(len(published) == len(tiles), "Unexpected split rows")
        if split == "holdout":
            expected = {
                a.split("_S1Hand")[0] for a, b in published if a.startswith("India_")
            }
            require(set(tiles) == expected, "Incomplete India test split")
        for tile in tiles:
            require(
                tile.startswith(plan["event"] + "_") and tile not in boxes,
                f"Unexpected event or duplicated tile: {tile}",
            )
            pair = (f"{tile}_S1Hand.tif", f"{tile}_LabelHand.tif")
            require(pair in published, f"Unpublished {split} pair: {tile}")
            boxes[tile] = footprint(catalog, tile, plan["s1_date"])
    for tile in dev["imagery_only"]:
        require(
            tile.startswith("India_") and tile not in boxes, "Unexpected context tile"
        )
        boxes[tile] = footprint(catalog, tile, dev["s1_date"], weak=True)
    for (a, x), (b, y) in combinations(boxes.items(), 2):
        overlap = [min(x[i + 2], y[i + 2]) - max(x[i], y[i]) for i in (0, 1)]
        require(min(overlap) <= 1e-10, f"Overlapping tiles: {a}, {b}")
    require(len(catalog.namelist()) == len(boxes), "Unexpected catalogue entries")
    return boxes


def histogram(values):
    codes, counts = np.unique(values, return_counts=True)
    return {str(int(code)): int(n) for code, n in zip(codes, counts)}


def check_scene(tile, bounds, reference, locked, weak=False):
    report = {}
    for role in ("S1Weak",) if weak else ("S1Hand", "LabelHand", "JRCWaterHand"):
        name = f"{tile}_{role}.tif"
        require(name in locked, f"Unregistered input: {name}")
        with rasterio.open(RAW / name) as src:
            require(
                src.crs == "EPSG:4326"
                and src.shape == (512, 512)
                and src.transform.is_rectilinear
                and src.transform.a > 0
                and src.transform.e < 0
                and np.allclose(src.bounds, bounds, rtol=0, atol=1e-10),
                f"Grid mismatch: {name}",
            )
            if role.startswith("S1"):
                require(
                    src.descriptions == ("VV", "VH") and src.dtypes == ("float32",) * 2,
                    f"Unexpected radar schema: {name}",
                )
                valid = np.isfinite(src.read()).all(axis=0) & (
                    src.read_masks() > 0
                ).all(axis=0)
                report["valid_radar_pixels"] = int(valid.sum())
                # Nearest-neighbour sampling for coverage only. No flood subtraction here.
                with WarpedVRT(
                    reference,
                    crs=src.crs,
                    transform=src.transform,
                    width=src.width,
                    height=src.height,
                    # Preserve unobserved pixels instead of remapping them to dry land.
                    src_nodata=0,
                    nodata=0,
                ) as vrt:
                    classes = vrt.read(1)
                require(
                    np.isin(classes, [0, 1, 2, 3]).all(),
                    f"Unrecognized land cover: {tile}",
                )
                usable = valid & (classes != 0)
                require(usable.any(), f"No usable water reference: {tile}")
                report["water_2015"] = histogram(classes)
                report["joint_reference_pixels"] = int(usable.sum())
            else:
                allowed = [-1, 0, 1] if role == "LabelHand" else [0, 1]
                values = src.read(1)
                require(
                    src.count == 1 and np.isin(values, allowed).all(), f"Codes: {name}"
                )
                report[role] = histogram(values)
                if role == "LabelHand":
                    require(
                        (valid & (values != -1) & (src.read_masks(1) > 0)).any(),
                        f"No usable labelled radar: {tile}",
                    )
    report["bbox"] = bounds
    return report


def check_map(dev, boxes):
    plan = read_json(ROOT / "manifests/nagaon.json")
    probe = dev["road_probe"]
    require(
        plan["country"] == "India" and plan["crs"] == "EPSG:32646",
        "Incorrect Nagaon study",
    )
    require(
        plan["snapshot"] == probe["snapshot"] and plan["radar_date"] == dev["s1_date"],
        "Source date mismatch",
    )
    w, s, e, n = plan["bounds"]
    require(
        plan["bounds"] == probe["bounds"]
        and 92.6 < w < e < 92.8
        and 26.2 < s < n < 26.4,
        "Incorrect Nagaon extent",
    )
    chips = dev["train"] + dev["valid"] + dev["imagery_only"]
    overlap = {
        key: boxes[key]
        for key in chips
        if boxes[key][0] < e
        and boxes[key][1] < n
        and boxes[key][2] > w
        and boxes[key][3] > s
    }
    require(
        plan["footprints"] == overlap,
        "Map footprints differ from the India radar catalogue",
    )
    packed = (ROOT / plan["osm"]).read_bytes()
    require(
        hashlib.sha256(packed).hexdigest() == plan["sha256"], "Wrong bundled extract"
    )
    saved = ET.fromstring(gzip.decompress(packed))
    original = ET.parse(RAW / probe["osm"]).getroot()
    for xml in (saved, original):
        bounds = xml.find("bounds")
        require(
            [float(bounds.attrib[k]) for k in ("minlon", "minlat", "maxlon", "maxlat")]
            == plan["bounds"],
            "OSM bounds mismatch",
        )

    def geometry(xml):
        return (
            {
                x.attrib["id"]: (x.attrib["lon"], x.attrib["lat"])
                for x in xml.findall("node")
            },
            {
                x.attrib["id"]: [ref.attrib["ref"] for ref in x.findall("nd")]
                for x in xml.findall("way")
            },
        )

    require(
        geometry(saved) == geometry(original), "Bundled and raw OSM geometry differ"
    )
    return {
        "study": plan["id"],
        "country": plan["country"],
        "radar_footprints": sorted(overlap),
    }


def main():
    locked = verify_assets()
    dev = read_json(ROOT / "manifests/india.json")
    final = read_json(ROOT / "manifests/india-test.json")
    with ZipFile(RAW / "catalog.zip") as catalog:
        boxes = check_splits(dev, final, catalog)
    probe = dev["road_probe"]
    tile = probe["tile"]
    osm = probe["osm"]
    require(tile in dev["train"] and osm in locked, "Missing development road snapshot")
    require(
        dev["reference"] in locked and dev["radar_units"] == "dB",
        "Unknown data profile",
    )
    with rasterio.open(RAW / dev["reference"]) as reference:
        require(
            reference.crs == "EPSG:4326"
            and reference.count == 1
            and reference.nodata == 0,
            "Bad reference grid",
        )
        scenes = {
            key: check_scene(
                key, boxes[key], reference, locked, key in dev["imagery_only"]
            )
            for key in dev["train"] + dev["valid"] + dev["imagery_only"]
        }
    report = {
        "warning": "Planning simulation • road closures are assumptions",
        "verified_assets": len(locked),
        "map": check_map(dev, boxes),
        "scenes": scenes,
        "held_out_footprints_only": len(final["holdout"]),
        "access": check_access(RAW / osm, probe["bounds"], probe),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError) as error:
        raise SystemExit(f"Data check failed: {error}") from error
