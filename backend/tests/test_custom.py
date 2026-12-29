"""Exercise custom-study admission without contacting map providers."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from floodlens import custom
from floodlens.api import create_app
from floodlens.db import ROOT, migrate
from floodlens.network import Plan, read_network
from floodlens.prepare import checksum


def image(radar=False, *, date="", x=610000, value=1):
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=32,
            height=32,
            count=2 if radar else 1,
            crs="EPSG:32630",
            transform=from_origin(x, 4661500, 10, 10),
            dtype="float32" if radar else "uint8",
            nodata=-9999 if radar else 255,
        ) as dst:
            if radar:
                dst.descriptions = ("VV", "VH")
                dst.update_tags(PRODUCT="Sentinel-1 RTC", UNITS="dB", BACKSCATTER="gamma0")
                dst.write(np.full((2, 32, 32), -14, dtype="float32"))
            else:
                a = np.full((32, 32), value, dtype="uint8")
                a[0, :3] = [0, 1, 255]
                dst.write(a, 1)
            if date:
                dst.update_tags(ACQUISITION_DATE=date)
        return memory.read()


def test_custom_files(monkeypatch):
    with TemporaryDirectory(dir=ROOT) as tmp:
        folder = Path(tmp)
        db = folder / "app.db"
        migrate(db)

        def capture(workspace, stage, profile):
            assert profile["date"] == "2018-04-17"
            assert profile["crs"] == "EPSG:32630"
            with rasterio.open(stage / "prior.tif") as src:
                assert src.read(1)[0, :3].tolist() == [4, 5, 0]
            if len(profile["masks"]) > 1:
                with rasterio.open(stage / "comparison.tif") as src:
                    assert src.read(1)[0, :3].tolist() == [0, 1, -1]
            workspace.cleanup()
            return {"id": stage.name}

        monkeypatch.setattr(custom, "start", capture)
        with TestClient(create_app(db)) as client:

            def send(radar, prior, mask=None):
                files = {
                    "radar": ("Example_20180417_VV_VH.tif", radar),
                    "reference": ("prior.tif", prior),
                }
                if mask:
                    files["mask"] = ("mask.tif", mask)
                return client.post("/api/v1/custom", files=files)

            radar = image(True, date="2018-04-17")
            prior = image()
            for args in [
                (b"bad", prior),
                (prior, radar),
                (radar, image(x=610010)),
                (radar, image(value=2)),
                (radar, image(date="2018-04-17")),
                (radar, prior, image(date="2017-04-17")),
                (radar, prior, prior),
                (image(True, date="2018-04-16"), prior),
            ]:
                r = send(*args)
                assert r.status_code == 422 and r.json()["message"]
            first = send(radar, prior)
            second = send(radar, prior, image(date="2018-04-17"))
            assert first.status_code == second.status_code == 202
            assert first.json() != second.json()
            repeat = send(radar, prior)
            assert repeat.status_code == 202 and repeat.json() != first.json()
            assert client.get("/api/v1/custom").status_code in (404, 405)
            assert client.post("/api/v1/custom/" + first.json()["id"]).status_code == 405


def test_no_hospital_or_surface_crossing_invented(tmp_path):
    osm = tmp_path / "test.osm"
    osm.write_text(
        """<osm>
        <node id="1" lon="-1.602" lat="42.04"/>
        <node id="2" lon="-1.600" lat="42.04"/>
        <node id="3" lon="-1.601" lat="42.039"/>
        <node id="4" lon="-1.601" lat="42.041"/>
        <way id="20"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/></way>
        <way id="30"><nd ref="3"/><nd ref="4"/><tag k="waterway" v="stream"/>
        <tag k="tunnel" v="culvert"/></way></osm>""",
        encoding="utf8",
    )
    plan = Plan(
        id="custom-test",
        name="Test",
        country="Spain",
        bounds=(-1.61, 42.03, -1.59, 42.05),
        crs="EPSG:32630",
        snapshot="",
        osm=str(osm),
        sha256=checksum(osm),
        snap_m=300,
        boundary_m=0,
        anchor="",
        footprints={},
        radar_date="2018-04-17",
    )
    graph, layers, _ = read_network(osm, plan)
    assert plan.anchor in graph
    assert not layers["hospitals"] and not layers["water"]
    assert len(layers["neighbourhoods"]) == 2
