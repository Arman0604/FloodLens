"""Build the offline vegetation overlay for the Nagaon map with backend dependencies.

Derived from ESA WorldCover 2021 v200, Zanaga et al. (2022).
https://doi.org/10.5281/zenodo.7254221 · https://creativecommons.org/licenses/by/4.0/
Only the basemap uses this cartographic generalization.
"""

import json
import sys
from hashlib import sha256
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import shapes, sieve
from rasterio.windows import Window, from_bounds
from shapely.geometry import box, mapping, shape

ROOT = Path(__file__).resolve().parents[1]
BENGAL = "--bengal" in sys.argv
CITY = "canning" if BENGAL else "nagaon"
TILE = "N21E087" if BENGAL else "N24E090"
SOURCE = (
    "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
    f"ESA_WorldCover_10m_2021_v200_{TILE}_Map.tif"
)
CACHE = ROOT / f"data/raw/{CITY}_worldcover.tif"
OUTPUT = ROOT / f"apps/web/public/{CITY}-vegetation.geojson"


def build() -> None:
    bounds = json.loads((ROOT / f"manifests/{CITY}.json").read_text())["bounds"]
    if not CACHE.exists():
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with (
            rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"),
            rasterio.open("/vsicurl/" + SOURCE) as src,
        ):
            region = from_bounds(*bounds, src.transform)
            window = Window(
                round(region.col_off),
                round(region.row_off),
                int(np.ceil(region.width)),
                int(np.ceil(region.height)),
            )
            values = src.read(1, window=window)
            with rasterio.open(
                CACHE,
                "w",
                driver="GTiff",
                width=window.width,
                height=window.height,
                count=1,
                dtype="uint8",
                crs=src.crs,
                transform=src.window_transform(window),
                compress="deflate",
            ) as out:
                out.write(values, 1)
    with rasterio.open(CACHE) as src:
        cells = src.read(1)
        transform = src.transform
    # Distinguish tree/shrub cover from grass, crops and herbaceous wetland.
    cover = np.select(
        [np.isin(cells, [10, 20, 95]), np.isin(cells, [30, 40, 90])], [1, 2], 0
    ).astype("uint8")
    cover = sieve(cover, size=8)
    clip = box(*bounds)
    features = []
    for geom, value in shapes(cover, mask=cover != 0, transform=transform):
        polygon = shape(geom).buffer(0).simplify(transform.a * 0.8).intersection(clip)
        if polygon.is_empty or not polygon.area:
            continue
        features.append(
            {
                "type": "Feature",
                "properties": {"cover": "trees" if value == 1 else "fields"},
                "geometry": mapping(polygon),
            }
        )
    layer = {
        "type": "FeatureCollection",
        "source": SOURCE,
        "source_cells_sha256": sha256(cells.tobytes()).hexdigest(),
        "attribution": "Zanaga et al. ESA WorldCover 2021 v200, CC BY 4.0, cropped and generalized",
        "features": features,
    }
    # Six decimals retain sub-metre precision for the 10 m source grid.
    rounded = json.loads(json.dumps(layer), parse_float=lambda x: round(float(x), 6))
    OUTPUT.write_text(json.dumps(rounded, separators=(",", ":")), encoding="utf-8")
    print(f"{len(features)} vegetation polygons in {OUTPUT.name}")


if __name__ == "__main__":
    build()
