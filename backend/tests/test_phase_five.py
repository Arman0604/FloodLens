"""Phase 5 admission, georegistration and mask checks with an isolated study."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from pyproj import Transformer
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from floodlens.api import create_app
from floodlens.db import migrate
from floodlens.jobs import work_once
from floodlens.prepare import prepare
from floodlens.radar.calibrate import calibrate
from floodlens.radar.dual import models, score, window_score
from floodlens.radar.expand import supplement
from floodlens.radar.process import BASELINE, DUAL, masks
from floodlens.radar.profile import RAW

URL = "/api/v1/studies/nagaon-v1/scenes"
DATE = "2016-08-12"


@pytest.fixture(scope="module")
def app():
    with TemporaryDirectory(prefix="floodlens-p5-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            yield db, client


def geotiff(
    crs="EPSG:4326",
    bands=("VV", "VH"),
    units="dB",
    west=92.70,
    raw=False,
    empty=False,
    acquired=DATE,
):
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=64,
            height=64,
            count=len(bands),
            dtype="float32",
            nodata=-9999,
            transform=from_origin(west, 26.31, 0.00009, 0.00009),
            crs=crs,
        ) as dst:
            dst.descriptions = bands
            dst.units = (units,) * len(bands)
            array = np.full((len(bands), 64, 64), -13, dtype="float32")
            array[-1, 10:25, 10:25] = -32
            array[0, 35:50, 35:50] = -9999
            if empty:
                array[:] = -9999
            dst.write(array)
            dst.update_tags(
                SENSOR="Sentinel-1",
                PROCESSING="raw" if raw else "GRD_sigma0_terrain_corrected",
                ACQUISITION_DATE=acquired,
            )
        return memory.read()


def send(client, content, acquired=DATE):
    return client.post(
        URL,
        files={"radar": ("../../ignore.tif", content, "image/tiff")},
        data={"acquired": acquired},
    )


def test_header_rejections_and_limits(app, monkeypatch):
    db, client = app
    for content, code in [
        (b"invalid", "invalid_tiff"),
        (b"II*\x00bad", "invalid_tiff"),
        (geotiff(crs=None), "invalid_crs"),
        (geotiff(bands=("VH", "VV")), "band_profile"),
        (geotiff(bands=("VV",)), "band_profile"),
        (geotiff(units="linear"), "invalid_units"),
        (geotiff(raw=True), "invalid_profile"),
        (geotiff(west=77.12), "no_overlap"),
    ]:
        reply = send(client, content)
        assert reply.status_code == 422 and reply.json()["code"] == code, reply.text
    assert send(client, geotiff(), "2016-08-10").json()["code"] == "wrong_date"
    assert (
        send(client, geotiff(acquired="2023-01-01"), "2023-01-01").json()["code"]
        == "unsupported_year"
    )
    assert (
        client.post(
            URL, data={"sample": "India_285297", "acquired": DATE, "graph_sha256": "old"}
        ).status_code
        == 409
    )
    for name, limit in [("MAX_BYTES", "1024"), ("MAX_BANDS", "1"), ("MAX_PIXELS", "4095")]:
        with monkeypatch.context() as patch:
            patch.setenv("FLOODLENS_" + name, limit)
            assert send(client, geotiff()).status_code == 413
    assert not (db.parent / "ignore.tif").exists()


def test_reference_and_radar_validity():
    data = np.array([[[-14] * 6], [[-22.5, -30, -30, -10, np.nan, -24]]], dtype="float32")
    result, _ = masks(data, np.array([[1, 3, 0, 0, 1, 2]]), np.ones((1, 6), dtype=bool), -22.5)
    assert result["water"].tolist() == [[1, 1, 1, 0, 255, 1]]
    assert result["new_water"].tolist() == [[1, 0, 255, 255, 255, 1]]
    assert result["unknown"].tolist() == [[0, 0, 1, 1, 1, 0]]


def test_upload_reprojection_without_labels(app):
    db, client = app
    response = send(client, geotiff())
    assert response.status_code == 202, response.text
    uid = response.json()["id"]
    assert work_once(db)
    job = client.get("/api/v1/jobs/" + uid).json()
    assert job["state"] == "succeeded", job
    url = "/api/v1/scenes/" + uid
    manifest = client.get(url).json()
    assert manifest["overlap"] == "partial" and manifest["water_iou"] is None
    assert manifest["radar_cells"] > 0 and manifest["labelled_cells"] == 0
    assert manifest["unknown_cells"] + manifest["assessed_cells"] == manifest["study_cells"]
    assert client.get(url + "/artifacts/manifest.json").json() == manifest
    assert client.get(url + "/artifacts/input.tif").status_code == 404
    assert client.get(url + "/artifacts/preview.png").content.startswith(b"\x89PNG")
    project = Transformer.from_crs(4326, 32646, always_xy=True)
    with (
        MemoryFile(client.get(url + "/artifacts/water.tif").content) as memory,
        memory.open() as water,
    ):
        assert water.crs.to_epsg() == 32646 and water.res == (10, 10)
        assert list(water.transform)[:6] == manifest["grid"]["transform"]
        # Known positions at the centres of a wet patch, dry patch and missing VV patch.
        for index, value in [(17, 1), (29, 0), (42, 255)]:
            d = (index + 0.5) * 0.00009
            xy = project.transform(92.70 + d, 26.31 - d)
            assert next(water.sample([xy]))[0] == value
    (db.parent / "scenes" / uid / "1" / "water.tif").write_bytes(b"changed")
    assert client.get(url + "/artifacts/water.tif").status_code == 409
    bad = send(client, geotiff(empty=True)).json()["id"]
    assert work_once(db)
    assert client.get("/api/v1/jobs/" + bad).json()["error_code"] == "no_valid_pixels"
    assert client.get("/api/v1/scenes/" + bad).status_code == 404


@pytest.mark.skipif(
    not (RAW / "India_1018317_S1Hand.tif").exists(), reason="Local India data required"
)
def test_india_reference_and_calibration(app):
    db, client = app
    assert calibrate() == BASELINE
    assert len(client.get(URL).json()["samples"]) >= 4
    reply = client.post(URL, data={"sample": "India_285297", "acquired": DATE})
    uid = reply.json()["id"]
    assert work_once(db)
    result = client.get("/api/v1/runs/" + uid).json()
    assert result["original_iou"] == pytest.approx(0.257835, abs=0.00001)
    assert result["water_iou"] > result["original_iou"]
    assert result["labelled_cells"] == 218587
    assert result["hospital_radar"] is False
    assert (
        result["labelled_cells"] < result["radar_cells"]
        and result["assessed_cells"] < result["radar_cells"]
    )
    directory = db.parent / "scenes" / uid / "1"
    assert result == json.loads((directory / "manifest.json").read_bytes())
    for artifact in result["artifacts"]:
        if artifact["name"].endswith(".tif"):
            with rasterio.open(directory / artifact["name"]) as src:
                assert list(src.transform)[:6] == result["grid"]["transform"]
                assert src.crs.to_epsg() == 32646
    with (
        rasterio.open(directory / "unknown.tif") as unknown,
        rasterio.open(directory / "new_water.tif") as new,
    ):
        assert (new.read(1)[unknown.read(1) == 1] == 255).all()


def test_prior_and_neighbour_rules():
    classes = np.array([0, 0, 0, 0, 3, 1], dtype="uint8")
    first = np.array([-20, -5, -20, np.nan, -5, -20])
    second = np.array([-20, -5, -5, -20, -5, -20])
    ref = supplement(classes, first, second, -13)
    assert ref.tolist() == [5, 4, 0, 0, 3, 1]
    result, _ = masks(np.full((2, 6), -20.0), ref, np.ones(6, dtype=bool), -13)
    assert result["new_water"].tolist() == [0, 1, 255, 255, 0, 1]
    # A processing window must see neighbours across the 256-column boundary.
    data = np.full((2, 20, 280), -20.0)
    data[:, :, 256:] = -5
    data[0, 10, 254] = np.nan
    with (
        MemoryFile() as mem,
        mem.open(
            driver="GTiff",
            width=280,
            height=20,
            count=2,
            dtype="float64",
            transform=from_origin(1, 1, 10, 10),
        ) as src,
    ):
        src.write(data)
        array = window_score(src, rasterio.windows.Window(0, 0, 256, 20))
        np.testing.assert_allclose(array, score(data)[:, :256])
        assert np.isnan(array[10, 254])


def test_multiyear_upload(app):
    db, client = app
    date = "2019-03-15"
    reply = send(client, geotiff(acquired=date), date)
    assert reply.status_code == 202
    assert work_once(db)
    report = client.get("/api/v1/scenes/" + reply.json()["id"]).json()
    assert report["reference_year"] == 2018
    assert all(y < 2019 for y in report["reference_years"])
    assert not report["prior_dates"]
    assert report["water_iou"] is None


@pytest.mark.skipif(
    not (RAW / "phase51/Assam_2022_prior.tif").exists(), reason="Expanded local data required"
)
def test_nagaon_scenes(app):
    db, client = app
    assert models() == DUAL
    dates = client.get(URL).json()["sample_dates"]
    for tile, date in [("Nagaon_20160812", DATE), ("Nagaon_20220618", "2022-06-18")]:
        assert dates[tile] == date
        assert client.post(URL, data={"sample": tile, "acquired": "2016-01-01"}).status_code == 422
        uid = client.post(URL, data={"sample": tile, "acquired": date}).json()["id"]
        assert work_once(db)
        r = client.get("/api/v1/scenes/" + uid).json()
        assert r["model_id"] == "assam-dual-gamma0-v2"
        assert r["hospital_radar"] and r["radar_cells"] == r["study_cells"]
        assert r["prior_cells"] > 0 and len(r["prior_dates"]) == 2
        assert max(r["prior_dates"]) < date
        assert r["unknown_cells"] + r["assessed_cells"] == r["study_cells"]
        assert (r["water_iou"] is None) == (date != "2016-08-12")
        directory = db.parent / "scenes" / uid / "1"
        with (
            rasterio.open(directory / "origin.tif") as origin,
            rasterio.open(directory / "unknown.tif") as unknown,
        ):
            src = origin.read(1)
            assert int((src == 100).sum()) == r["prior_cells"]
            assert np.array_equal(src == 0, unknown.read(1) == 1)
