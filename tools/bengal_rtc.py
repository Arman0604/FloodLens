"""Canning, West Bengal. Orbit 12, pre- and post-Amphan Sentinel-1 RTC."""

from assam_rtc import extract, RAW, ROOT
from concurrent.futures import ThreadPoolExecutor
import json
from hashlib import sha256

BOUNDS = (88.625, 22.28, 88.70, 22.35)
ITEMS = {
    "BengalPrior_20200507": "S1A_IW_GRDH_1SDV_20200507T121229_20200507T121254_032459_03C246_rtc",
    "BengalPrior_20200519": "S1A_IW_GRDH_1SDV_20200519T121230_20200519T121255_032634_03C797_rtc",
    "Canning_20200525": "S1B_IW_GRDH_1SDV_20200525T121151_20200525T121216_021738_029423_rtc",
    "Canning_20200531": "S1A_IW_GRDH_1SDV_20200531T121231_20200531T121256_032809_03CCE0_rtc",
}


def fetch(k):
    record = RAW / (k + ".json")
    if record.exists() and (RAW / (k + "_RTC.tif")).exists():
        saved = json.loads(record.read_bytes())
        if (
            saved["source"].endswith(ITEMS[k])
            and sha256((ROOT / saved["path"]).read_bytes()).hexdigest() == saved["sha256"]
        ):
            return saved
    data = extract(k, extent=BOUNDS, item_id=ITEMS[k], orbit=12, epsg=32645)
    record.write_text(json.dumps(data))
    return data


if __name__ == "__main__":
    RAW.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(fetch, ITEMS))
    (ROOT / "manifests/bengal-rtc.json").write_text(json.dumps(rows, indent=2))
