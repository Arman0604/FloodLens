"""Model admission, training isolation, overlap blending and India development replay."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient

from floodlens.api import create_app
from floodlens.db import migrate
from floodlens.jobs import work_once
from floodlens.learning import registry
from floodlens.learning.data import CONFIG, pair, verify_splits
from floodlens.prepare import prepare
from floodlens.radar.profile import RAW

URL = "/api/v1/studies/nagaon-v1/scenes"
TILE = "India_285297"
MODELS = (
    *CONFIG["architectures"],
    *registry.EXTENSION["parents"],
    *registry.ADVANCED["architectures"],
)


def test_training_and_masking():
    torch = pytest.importorskip("torch")
    from floodlens.learning.model import UNet, predict
    from floodlens.learning.train import loss, select_threshold

    with pytest.raises(ValueError, match="Outside"):
        pair(TILE, "sigma0")
    y = torch.tensor([1, 0, -1])
    z = torch.tensor([0.5, -0.5, 8.0], requires_grad=True)
    error = loss(z, y)
    error.backward()
    assert z.grad[2].item() == 0
    assert error.item() == pytest.approx(loss(z[:2], y[:2]).item())
    assert select_threshold(np.array([0.9, 0.2, 0.9]), y.numpy())["iou"] == 1
    net = UNet(4)
    torch.set_num_threads(2)
    for param in net.parameters():
        param.data.zero_()
    raw = np.ones((2, 153, 207), dtype="float32")
    raw[0, 95, 96] = np.nan
    output = predict(net, raw, {"mean": [0, 0], "std": [1, 1]}, 128, 96)
    assert not net.training and output.shape == (153, 207)
    assert np.isnan(output[95, 96])
    assert np.allclose(output[np.isfinite(raw).all(axis=0)], 0.5)


def test_pooled_calibration_and_dry_tile():
    torch = pytest.importorskip("torch")
    from floodlens.learning.advance import objective
    from floodlens.learning.calibrate import threshold_curve
    from floodlens.learning.data import Pair
    from floodlens.learning.evaluate import summary

    z = torch.tensor([0.5, -0.5, 8.0], requires_grad=True)
    objective(z, torch.tensor([1, 0, -1]), 0.7).backward()
    assert z.grad[2].item() == 0
    data = [
        Pair("wet", "sigma0", np.array([0.9, 0.8, 0.3]), np.array([1, 1, 0]), {}),
        Pair("dry", "sigma0", np.array([0.6, 0.99], dtype="float32"), np.array([0, -1]), {}),
    ]
    curve = threshold_curve(data, lambda item: item.raw, pooled=True)
    assert curve["pooled_iou"] == 1
    assert curve["threshold"] == 0.65
    assert curve["tile_iou"]["dry"] is None
    assert summary(2, 1, 1)["water_iou"] == 0.5
    assert summary(0, 0, 0)["water_iou"] is None


def test_absent_or_damaged_models(monkeypatch):
    with TemporaryDirectory(prefix="floodlens-weights-") as directory:
        root = Path(directory)
        monkeypatch.setattr(registry, "WEIGHTS", root)
        (root / (MODELS[1] + ".pt")).write_bytes(b"wrong checkpoint")
        options = registry.catalog()
        assert [d.id for d in options] == ["baseline", *MODELS]
        assert options[0].id == "baseline" and options[0].available
        assert all(not d.available and d.problem for d in options[1:])
        for name in MODELS:
            with pytest.raises(ValueError, match="unavailable"):
                registry.checked(name)


@pytest.mark.skipif(
    not (RAW / (TILE + "_S1Hand.tif")).is_file()
    or not all(d.available for d in registry.catalog()),
    reason="Local India working set and trained models required",
)
def test_development_run_to_access(monkeypatch):
    verify_splits()
    with TemporaryDirectory(prefix="floodlens-model-") as directory:
        root = Path(directory)
        db = root / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            parent = client.get("/api/v1/scenarios/open").json()
            info = client.get(URL).json()

            def submit(model):
                return client.post(
                    URL,
                    data={
                        "predictor": model,
                        "sample": TILE,
                        "acquired": info["sample_dates"][TILE],
                    },
                )

            assert submit("arbitrary").status_code == 422
            with monkeypatch.context() as context:
                context.setattr(registry, "WEIGHTS", root)
                assert submit(MODELS[0]).status_code == 409
            for model in MODELS:
                reply = submit(model)
                assert reply.status_code == 202
                uid = reply.json()["id"]
                assert work_once(db)
                job = client.get("/api/v1/jobs/" + uid).json()
                assert job["state"] == "succeeded", job
                url = "/api/v1/scenes/" + uid
                r = client.get(url).json()
                assert r["model_id"] == model and r["threshold_db"] is None
                run = registry.checked(model)[1]
                assert r["header"]["decision_policy"] == run["operating_policy"]
                curve = run["models"][model]["calibration"]["sigma0"]
                assert r["probability_threshold"] == curve["threshold"]
                assert TILE not in curve["tile_iou"]
                assert not set(curve["tile_iou"]) & set(CONFIG["train"] + CONFIG["weak_train"])
                assert r["labelled_cells"] == 218587 and r["water_iou"] is not None
                assert (
                    r["checkpoint_sha256"] == registry.checked(model)[1]["models"][model]["sha256"]
                )
                folder = root / "scenes" / uid / "1"
                with (
                    rasterio.open(folder / "probability.tif") as prob,
                    rasterio.open(folder / "water.tif") as water,
                ):
                    assert prob.transform == water.transform and prob.crs == water.crs
                    assert prob.shape == water.shape
                    p = prob.read(1)
                    w = water.read(1)
                    ok = w != 255
                    assert np.array_equal(np.isfinite(p), ok)
                    assert np.array_equal(w[ok], p[ok] >= r["probability_threshold"])
                impact = client.get(url + "/impact").json()
                assert len(impact["roads"]) == 7527
                response = client.post(
                    url + "/impact/preview",
                    json=dict(
                        measurement_id=impact["measurement_id"],
                        parent_id="open",
                        parent_digest=parent["scenario_digest"],
                        exposure_pct=20,
                    ),
                )
                assert response.status_code == 200 and len(response.json()["access"]) == 8
                print(model, r["water_iou"], r["water_cells"], r["new_water_cells"])
