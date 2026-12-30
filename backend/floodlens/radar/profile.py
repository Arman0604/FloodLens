"""Local, bounded GeoTIFF profile checks shared by import and the worker."""

from __future__ import annotations

import json
import math
import os
from datetime import date
from pathlib import Path
from typing import Any, Literal

import rasterio
from pydantic import BaseModel
from rasterio.warp import transform_bounds

from ..db import BENGAL, CUSTOM, ROOT
from ..prepare import checksum

_LOCAL_DATA = Path(__file__).resolve().parents[2]
_LOCAL_MANIFESTS = _LOCAL_DATA / "manifests"
MANIFESTS = ROOT / "manifests" if (ROOT / "manifests").is_dir() else _LOCAL_MANIFESTS
PLAN = json.loads((MANIFESTS / "india.json").read_bytes())
ASSETS = {Path(a["path"]).name: a for a in json.loads((MANIFESTS / "assets.json").read_bytes())}
FILES = {a["sha256"]: name for name, a in ASSETS.items() if "_S1" in name}
RTC_MANIFEST = "bengal-rtc.json" if BENGAL else "assam-rtc.json"
RTC = {
    Path(a["path"]).name.removesuffix("_RTC.tif"): a
    for a in json.loads((MANIFESTS / RTC_MANIFEST).read_bytes())
    if ("/Canning_" if BENGAL else "/Nagaon_") in a["path"]
}
if CUSTOM:
    RTC = {CUSTOM["tile"]: CUSTOM["radar"]}
    ASSETS = {Path(a["path"]).name: a for a in CUSTOM["masks"]}
    FILES = {}
for key, item in RTC.items():
    ASSETS[key + "_RTC.tif"] = item
    FILES[item["sha256"]] = key + "_RTC.tif"
RAW = ROOT / "data/raw" if (ROOT / "data/raw").is_dir() else _LOCAL_DATA / "data/raw"
PROFILE = "Sentinel-1 GRD sigma0 • calibrated, terrain-corrected • VV/VH dB"
GEO = "EPSG:4326"
METRIC = CUSTOM["crs"] if CUSTOM else "EPSG:32645" if BENGAL else "EPSG:32646"
Bounds = tuple[float, float, float, float]
Region = Literal["full", "nw", "ne", "sw", "se"]
REGION_LABELS: dict[Region, str] = {
    "full": "Whole study area",
    "nw": "North-West (Q1)",
    "ne": "North-East (Q2)",
    "sw": "South-West (Q3)",
    "se": "South-East (Q4)",
}
WARNING = "Planning simulation • road closures are assumptions"


class RegionInfo(BaseModel):
    id: Region
    label: str
    bounds: Bounds


def region_bounds(study_bounds: Bounds, region: Region) -> Bounds:
    w, s, e, n = study_bounds
    if region == "full":
        return study_bounds
    mid_lon = (w + e) / 2
    mid_lat = (s + n) / 2
    if region == "nw":
        return (w, mid_lat, mid_lon, n)
    if region == "ne":
        return (mid_lon, mid_lat, e, n)
    if region == "sw":
        return (w, s, mid_lon, mid_lat)
    return (mid_lon, s, e, mid_lat)


def region_catalog(study_bounds: Bounds) -> list[RegionInfo]:
    return [
        RegionInfo(id=key, label=label, bounds=region_bounds(study_bounds, key))
        for key, label in REGION_LABELS.items()
    ]


def region_inside(lon: Any, lat: Any, study_bounds: Bounds, region: Region) -> Any:
    west, south, east, north = region_bounds(study_bounds, region)
    return (lon >= west) & (lon < east) & (lat >= south) & (lat < north)


def bounds_overlap(a: Bounds, b: Bounds) -> bool:
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


class InvalidScene(ValueError):
    def __init__(self, code: str, message: str, field: str = "radar", status: int = 422):
        self.code, self.field, self.status = code, field, status
        super().__init__(message)


class Limits(BaseModel):
    max_bytes: int
    max_pixels: int
    max_bands: int


def limits() -> Limits:
    return Limits(
        max_bytes=int(os.getenv("FLOODLENS_MAX_BYTES", 64 * 1024**2)),
        max_pixels=int(os.getenv("FLOODLENS_MAX_PIXELS", 16_000_000)),
        max_bands=int(os.getenv("FLOODLENS_MAX_BANDS", 2)),
    )


class Header(BaseModel):
    predictor: str = "baseline"
    decision_policy: str | None = None
    region: Region = "full"
    crs: str
    transform: list[float]
    bounds: Bounds
    width: int
    height: int
    nodata: str | None
    bands: tuple[str, str] = ("VV", "VH")
    units: str = "dB"
    profile: str = PROFILE
    acquired: date
    sha256: str
    bytes: int
    source: str
    rights: str
    tile: str | None
    split: str
    verification: str


def local_env() -> Any:
    return rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_PAM_ENABLED="NO",
        PROJ_NETWORK="OFF",
        GDAL_CACHEMAX=64 * 1024**2,
        GDAL_NUM_THREADS="1",
        GTIFF_HONOUR_NEGATIVE_SCALEY="NO",
    )


def approved(name: str) -> Path:
    if name not in ASSETS:
        raise InvalidScene(
            "missing_input", "The pinned local dataset is absent or changed.", "source", 409
        )
    rel = str(ASSETS[name]["path"])
    path: Path = ROOT / rel
    if not path.is_file():
        alt = _LOCAL_DATA / rel
        if alt.is_file():
            path = alt
    if not path.is_file() or checksum(path) != ASSETS[name]["sha256"]:
        raise InvalidScene(
            "missing_input", "The pinned local dataset is absent or changed.", "source", 409
        )
    return path


def sample_name(tile: str) -> str:
    if tile in RTC:
        return tile + "_RTC.tif"
    return tile + ("_S1Weak.tif" if tile in PLAN["imagery_only"] else "_S1Hand.tif")


def inspect(path: Path, acquired: date, bounds: Bounds) -> Header:
    size = path.stat().st_size
    cap = limits()
    if size > cap.max_bytes:
        raise InvalidScene("too_large", "GeoTIFF exceeds the upload byte limit.", status=413)
    with path.open("rb") as f:
        if f.read(4) not in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
            raise InvalidScene("invalid_tiff", "Select a georeferenced GeoTIFF.")
    sha = checksum(path)
    name = FILES.get(sha)
    tile = name.split("_S1")[0].removesuffix("_RTC.tif") if name else None
    rtc = tile in RTC
    try:
        with local_env(), rasterio.open(path, driver="GTiff", sharing=False) as src:
            if (
                src.width * src.height > cap.max_pixels
                or max(src.width, src.height) > 16384
                or src.count > cap.max_bands
                or any(h * w > min(cap.max_pixels, 4_194_304) for h, w in src.block_shapes)
            ):
                raise InvalidScene(
                    "decoded_limit",
                    "Raster dimensions, block size or band count exceed limits.",
                    status=413,
                )
            if (
                src.count != 2
                or src.descriptions != ("VV", "VH")
                or src.dtypes != ("float32", "float32")
            ):
                raise InvalidScene("band_profile", "Expected two float32 bands named VV then VH.")
            if not src.crs or src.crs.to_epsg() not in (4326, int(METRIC.split(":")[1])):
                raise InvalidScene("invalid_crs", f"A CRS of EPSG:4326 or {METRIC} is required.")
            t = src.transform
            if not all(math.isfinite(x) for x in t) or not (
                t.a > 0 and t.e < 0 and t.b == 0 and t.d == 0
            ):
                raise InvalidScene("invalid_transform", "Expected a finite north-up geotransform.")
            west, south, east, north = transform_bounds(src.crs, GEO, *src.bounds)
            if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
                raise InvalidScene("invalid_extent", "Invalid geographic extent.")
            if min(east, bounds[2]) <= max(west, bounds[0]) or min(north, bounds[3]) <= max(
                south, bounds[1]
            ):
                raise InvalidScene("no_overlap", "Radar image does not overlap the selected study.")
            if src.scales != (1.0, 1.0) or src.offsets != (0.0, 0.0):
                raise InvalidScene(
                    "invalid_units", "Apply scaling before uploading calibrated dB values."
                )
            # Reject incompatible source resolutions before allocating a working grid.
            dx, dy = t.a, -t.e
            if src.crs.to_epsg() == 4326:
                dx *= 111320 * math.cos(math.radians((bounds[1] + bounds[3]) / 2))
                dy *= 110800
            if not (8 <= dx <= 12 and 8 <= dy <= 12):
                raise InvalidScene(
                    "invalid_resolution", "Expected approximately 10 m pixels (8–12 m per axis)."
                )
            if name:
                if acquired.isoformat() != ASSETS[name]["source_date"]:
                    raise InvalidScene(
                        "wrong_date",
                        "Acquisition date differs from the India catalogue.",
                        "acquired",
                    )
            else:
                if src.units != ("dB", "dB"):
                    raise InvalidScene("invalid_units", "Both bands must have embedded dB units.")
                tags = src.tags()
                if (
                    tags.get("SENSOR") != "Sentinel-1"
                    or tags.get("PROCESSING") != "GRD_sigma0_terrain_corrected"
                ):
                    raise InvalidScene(
                        "invalid_profile",
                        "Missing Sentinel-1 GRD processing tags. Raw products are unsupported.",
                    )
                if tags.get("ACQUISITION_DATE") != acquired.isoformat():
                    raise InvalidScene(
                        "wrong_date", "Date must match the embedded ACQUISITION_DATE.", "acquired"
                    )
            if BENGAL and acquired.year != 2020:
                raise InvalidScene("unsupported_year", "Choose a 2020 acquisition.", "acquired")
            if not CUSTOM and not 2016 <= acquired.year <= 2022:
                raise InvalidScene(
                    "unsupported_year",
                    "This Assam profile covers acquisitions from 2016 through 2022.",
                    "acquired",
                )
            return Header(
                profile="Sentinel-1 RTC gamma0 • terrain-corrected • VV/VH dB" if rtc else PROFILE,
                crs=src.crs.to_string(),
                transform=list(t)[:6],
                bounds=(west, south, east, north),
                width=src.width,
                height=src.height,
                nodata=str(src.nodata) if src.nodata is not None else None,
                acquired=acquired,
                sha256=sha,
                bytes=size,
                source=ASSETS[name]["source"] if name else "Local upload",
                rights=ASSETS[name]["rights"] if name else "User-supplied • local use only",
                tile=tile,
                split="train"
                if tile in PLAN["train"]
                else "valid"
                if tile in PLAN["valid"]
                else "context"
                if name
                else "upload",
                verification="Uploaded RTC checksum"
                if CUSTOM
                else "Pinned Copernicus RTC checksum"
                if rtc
                else "Pinned Sen1Floods11 checksum"
                if name
                else "Embedded product metadata",
            )
    except InvalidScene:
        raise
    except (ValueError, OSError, rasterio.errors.RasterioError, OverflowError) as exc:
        raise InvalidScene("invalid_tiff", "GeoTIFF header or coordinates cannot be read.") from exc
