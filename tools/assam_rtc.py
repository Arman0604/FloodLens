"""Download only the study and calibration windows of public Sentinel-1 RTC COGs."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

import numpy as np
import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import Window

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw/phase51"
CATALOG = "https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc/items/"
ITEMS = {
    "Prior_20160109": "S1A_IW_GRDH_1SDV_20160109T234644_20160109T234709_009424_00DA7C_rtc",
    "Prior_20160202": "S1A_IW_GRDH_1SDV_20160202T234643_20160202T234708_009774_00E4AD_rtc",
    "Prior_20220101": "S1A_IW_GRDH_1SDV_20220101T234715_20220101T234740_041274_04E7D7_rtc",
    "Prior_20220206": "S1A_IW_GRDH_1SDV_20220206T234713_20220206T234738_041799_04F99B_rtc",
    "Nagaon_20160812": "S1A_IW_GRDH_1SDV_20160812T234651_20160812T234716_012574_013B43_rtc",
    "Nagaon_20220618": "S1A_IW_GRDH_1SDV_20220618T234718_20220618T234743_043724_05385D_rtc",
    "Validation_20160812": "S1A_IW_GRDH_1SDV_20160812T234622_20160812T234651_012574_013B43_rtc",
    "Train_20160812": "S1A_IW_GRDH_1SDV_20160812T234622_20160812T234651_012574_013B43_rtc",
}


def read(url):
    with urlopen(url, timeout=60) as stream:
        return json.load(stream)


def extract(key, *, extent=None, output=RAW, item_id=None, orbit=77, epsg=32646):
    source = CATALOG + (item_id or ITEMS[key if extent is None else "Nagaon_20160812"])
    item = read(source)
    assert item["properties"]["sat:relative_orbit"] == orbit
    date = item["properties"]["datetime"][:10]
    assert date.replace("-", "") == key.split("_")[-1]
    if extent is not None:
        bounds = extent
    elif key.startswith(("Validation", "Train")):
        tile = "India_1018317" if key.startswith("Validation") else "India_773682"
        with rasterio.open(RAW.parent / (tile + "_LabelHand.tif")) as validation:
            bounds = validation.bounds
    else:
        bounds = json.loads((ROOT / "manifests/nagaon.json").read_bytes())["bounds"]
    bands = []
    transform = None
    urls = {}
    for band in ["vv", "vh"]:
        asset = item["assets"][band]
        href = asset["href"]
        assert href.startswith("https://sentinel1euwestrtc.blob.core.windows.net/")
        assert "gamma naught" in asset["description"]
        urls[band] = {"source": href, "checksum": asset["file:checksum"]}
        signed = read(
            "https://planetarycomputer.microsoft.com/api/sas/v1/sign?href=" + quote(href, safe="")
        )
        with (
            rasterio.Env(
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                GDAL_HTTP_TIMEOUT="45",
                GDAL_HTTP_MAX_RETRY="3",
                GDAL_HTTP_MULTIRANGE="SERIAL",
            ),
            rasterio.open("/vsicurl/" + signed["href"]) as src,
        ):
            assert src.crs.to_epsg() == epsg and src.res == (10, 10)
            window = src.window(*transform_bounds("EPSG:4326", src.crs, *bounds))
            win = Window(
                int(window.col_off) - 1,
                int(window.row_off) - 1,
                int(window.width) + 4,
                int(window.height) + 4,
            )
            if bands:
                assert src.window_transform(win) == transform
            transform = src.window_transform(win)
            raw = src.read(1, window=win, masked=True).filled(np.nan)
            raw[~np.isfinite(raw) | (raw <= 0)] = np.nan
            bands.append(10 * np.log10(raw))
    data = np.stack(bands)
    valid = np.isfinite(data).all(axis=0)
    if not valid.any():
        raise ValueError("No radar coverage for " + key)
    data[:, ~valid] = np.nan
    path = output / (key + "_RTC.tif")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[2],
        height=data.shape[1],
        crs=f"EPSG:{epsg}",
        transform=transform,
        count=2,
        dtype="float32",
        nodata=np.nan,
        tiled=True,
        compress="deflate",
    ) as dst:
        dst.write(data)
        dst.descriptions = ("VV", "VH")
        dst.units = ("dB", "dB")
        dst.update_tags(
            SENSOR="Sentinel-1", PROCESSING="GRD_gamma0_RTC", ACQUISITION_DATE=date, ITEM=item["id"]
        )
    print(key, int(valid.sum()), data.shape, flush=True)
    return dict(
        path=path.relative_to(ROOT).as_posix(),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        bytes=path.stat().st_size,
        source=source,
        source_date=date,
        rights="Contains modified Copernicus Sentinel data via Microsoft Planetary Computer",
        bands=urls,
    )


if __name__ == "__main__":
    RAW.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(3) as pool:
        products = list(pool.map(extract, ITEMS))
    (ROOT / "manifests/assam-rtc.json").write_text(
        json.dumps(products, indent=2) + "\n", encoding="utf8", newline="\n"
    )
