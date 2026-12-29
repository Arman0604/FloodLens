"""Bounded, role-specific GeoTIFF checks before any network lookup."""

import math
import re
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from rasterio.warp import transform_bounds

from .prepare import checksum
from .radar.profile import GEO, limits, local_env


def dataset(path: Path) -> Any:
    with path.open("rb") as stream:
        if stream.read(4) not in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"):
            raise ValueError("Expected a GeoTIFF file.")
    src = rasterio.open(path, driver="GTiff", sharing=False)
    if (
        src.width * src.height > limits().max_pixels
        or max(src.shape) > 16384
        or src.count > 2
        or any(h * w > 4194304 for h, w in src.block_shapes)
    ):
        src.close()
        raise ValueError("Raster dimensions or band count exceed the upload limits.")
    return src


def asset(path: Path, source: str) -> dict[str, Any]:
    return dict(
        path=path.as_posix(),
        sha256=checksum(path),
        source=source,
        rights="User-supplied · local use",
        years=[],
    )


def acquired(tags: dict[str, str], filename: str) -> date | None:
    dates = set()
    for value in [tags.get("ACQUISITION_DATE", ""), tags.get("ACQUISITION_DATETIME", ""), filename]:
        match = re.search(r"(?<!\d)(20\d\d)[_-]?(\d\d)[_-]?(\d\d)(?!\d)", value)
        if match:
            dates.add(date(*map(int, match.groups())))
        elif value and value != filename:
            raise ValueError("Invalid acquisition date.")
    if len(dates) > 1:
        raise ValueError("File name and acquisition date disagree.")
    return next(iter(dates), None)


def validate(folder: Path, names: dict[str, str]) -> dict[str, Any]:
    field = "Radar imagery"
    try:
        path = folder / "radar.tif"
        with local_env(), dataset(path) as radar:
            tags = radar.tags()
            if radar.descriptions != ("VV", "VH") or radar.dtypes != ("float32", "float32"):
                raise ValueError("Expected two float32 bands named VV then VH.")
            if (tags.get("UNITS", "").lower() != "db" and radar.units != ("dB", "dB")) or (
                radar.scales != (1, 1) or radar.offsets != (0, 0)
            ):
                raise ValueError("Expected calibrated dB units without scaling.")
            product = " ".join(
                tags.get(k, "") for k in ("PRODUCT", "SENSOR", "PROCESSING", "BACKSCATTER")
            ).lower()
            if (
                "sentinel-1" not in product
                or "gamma0" not in product
                or ("rtc" not in product and "terrain" not in product)
            ):
                raise ValueError("Expected Sentinel-1 terrain-corrected gamma0 metadata.")
            event = acquired(tags, names["radar"])
            if not event or not date(2014, 4, 3) <= event <= date.today():
                raise ValueError(
                    "Provide a valid acquisition date in metadata or the filename (YYYYMMDD)."
                )
            epsg = radar.crs.to_epsg() if radar.crs else None
            if not epsg or not (32601 <= epsg <= 32660 or 32701 <= epsg <= 32760 or epsg == 4326):
                raise ValueError("Use a WGS84 UTM or EPSG:4326 grid.")
            t = radar.transform
            if t.b or t.d or t.a <= 0 or t.e >= 0 or not all(map(math.isfinite, t)):
                raise ValueError("Expected a north-up grid.")
            bounds = transform_bounds(radar.crs, GEO, *radar.bounds)
            w, s, e, n = bounds
            if not (-180 <= w < e <= 180 and -80 <= s < n <= 84):
                raise ValueError("Invalid or unsupported geographic extent.")
            dx, dy = t.a, -t.e
            if epsg == 4326:
                dx *= 111320 * math.cos(math.radians((s + n) / 2))
                dy *= 110800
                epsg = (32600 if s + n >= 0 else 32700) + 1 + int((w + e + 360) // 12)
            if not (8 <= dx <= 12 and 8 <= dy <= 12):
                raise ValueError("Expected 8–12 metre pixels.")
            crs = f"EPSG:{epsg}"
            left, bottom, right, top = transform_bounds(GEO, crs, *bounds)
            if (right - left) * (top - bottom) > 1.7e9 or max(
                (right - left) / (top - bottom), (top - bottom) / (right - left)
            ) > 20:
                raise ValueError("Use a smaller, less elongated radar crop.")
            valid = np.ones(radar.shape, dtype=bool)
            for i in (1, 2):
                band = radar.read(i, masked=True).filled(np.nan)
                valid &= np.isfinite(band)
            if not valid.any():
                raise ValueError("No valid VV/VH pixels.")
            radar_asset = asset(path, tags.get("SOURCE") or "Uploaded Sentinel-1 RTC")
            radar_asset["source_date"] = event.isoformat()
            masks = []
            for role in ("reference", "mask"):
                if role not in names:
                    continue
                prior = role == "reference"
                field = "Pre-flood reference" if prior else "Comparison mask"
                source = folder / (role + ".tif")
                with dataset(source) as ds:
                    if ds.count != 1 or ds.dtypes != ("uint8",) or ds.nodata not in (None, 255):
                        raise ValueError(
                            "Expected one uint8 band with 0 for land, 1 for water and 255 for unknown."
                        )
                    if (
                        ds.crs != radar.crs
                        or ds.shape != radar.shape
                        or not ds.transform.almost_equals(radar.transform, precision=1e-9)
                    ):
                        raise ValueError(
                            "CRS, dimensions and pixel alignment must match the radar file."
                        )
                    metadata = ds.tags()
                    stamp = acquired(metadata, names[role])
                    info = (names[role] + " " + metadata.get("PROCESSING", "")).lower()
                    if prior and (
                        (stamp and stamp >= event) or "proxy" in info or "labelhand" in info
                    ):
                        raise ValueError("Choose a pre-event water reference, not the event mask.")
                    if not prior and (
                        (stamp and stamp != event) or re.search(r"pre[-_ ]?(event|flood)", info)
                    ):
                        raise ValueError("Choose an event mask for the radar date.")
                    if not prior and checksum(source) == checksum(folder / "reference.tif"):
                        raise ValueError("The comparison and pre-flood files are identical.")
                    data = ds.read(1, masked=True).filled(255)
                    if not np.isin(data, [0, 1, 255]).all() or not ((data != 255) & valid).any():
                        raise ValueError(
                            "Use 0, 1 and optional 255 with valid pixels over the radar."
                        )
                    target = folder / ("prior.tif" if prior else "comparison.tif")
                    with rasterio.open(
                        target,
                        "w",
                        driver="GTiff",
                        dtype="uint8" if prior else "int16",
                        width=ds.width,
                        height=ds.height,
                        crs=ds.crs,
                        transform=ds.transform,
                        count=2 if prior else 1,
                        compress="deflate",
                        nodata=0 if prior else -1,
                    ) as dest:
                        if prior:
                            dest.write(np.where(data == 255, 0, data + 4).astype("uint8"), 1)
                            dest.write(np.where(data == 255, 0, 101).astype("uint8"), 2)
                        else:
                            dest.write(np.where(data == 255, -1, data.astype("int16")), 1)
                    label = (
                        "Uploaded pre-flood water"
                        if prior
                        else "Uploaded water proxy"
                        if "proxy" in info
                        else "Uploaded comparison mask"
                    )
                    masks.append(asset(target, label + " · " + metadata.get("SOURCE", names[role])))
            return dict(
                bounds=bounds,
                crs=crs,
                date=event.isoformat(),
                tile="Custom_" + event.strftime("%Y%m%d"),
                radar=radar_asset,
                masks=masks,
            )
    except ValueError as exc:
        raise ValueError(f"{field} — {exc}") from exc
    except (OSError, rasterio.errors.RasterioError, OverflowError) as exc:
        raise ValueError(
            f"{field} — unable to decode the GeoTIFF. Check the file and projection."
        ) from exc
