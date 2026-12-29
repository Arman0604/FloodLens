"""Independent controls for graph sensitivity, paired support and budgeted reduction."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from floodlens.api import create_app
from floodlens.db import DB
from floodlens.graph.routing import Arc, Network
from floodlens.robust.archive import history, read_report
from floodlens.robust.failures import access_states, reduce_errors, replay, witness
from floodlens.robust.metrics import compare, counts, perturb, transitions, water


def test_perturbations_and_shared_support():
    x = np.arange(2 * 31 * 39, dtype=np.float32).reshape(2, 31, 39)
    source = x.copy()
    y = perturb(x, "shift", 42)
    assert np.isnan(y[:, :, 0]).all()
    assert np.array_equal(y[:, :, 1:], x[:, :, :-1])
    z = perturb(x, "coarse", 42)
    assert z.shape == x.shape and z[0, 0, 0] == z[0, 1, 1] == x[0, :2, :2].mean()
    mask = perturb(x, "mask", 42)
    assert np.array_equal(mask, perturb(x, "mask", 42), equal_nan=True)
    assert not np.array_equal(mask, perturb(x, "mask", 43), equal_nan=True)
    assert np.array_equal(x, source)
    good = np.isfinite(mask[0])
    assert 0.08 < (~good).mean() < 0.12
    assert water(good, np.ones_like(good), good)["iou"] == 1
    assert counts(0, 0, 0, 0)["f1"] is None


def test_two_required_failures_and_equal_road_accuracy():
    net = Network(
        "sabhx",
        [
            Arc("s", "a", "a", "a", 1),
            Arc("s", "b", "b", "b", 1),
            Arc("a", "h", "c", "c", 1),
            Arc("b", "h", "d", "d", 1),
            Arc("s", "x", "x", "x", 1),
        ],
    )
    pairs = {"origin / hospital": ("s", "h")}
    key = next(iter(pairs))
    truth = {s: False for s in net.roads}
    cut = {**truth, "a": True, "b": True}
    harmless = {**truth, "a": True, "c": True}
    assert compare(truth, cut)["fp"] == compare(truth, harmless)["fp"] == 2
    assert access_states(net, cut, pairs)[0][key] is False
    assert access_states(net, harmless, pairs)[0][key] is True
    assert access_states(net, {**cut, "b": None}, pairs)[0][key] is None
    pred = {**cut, "x": True}
    case = witness(net, truth, pred, key, ("s", "h"), True, False, synthetic=True)
    assert case["complete"] and case["reduced"] == ["a", "b"]
    assert replay(net, case, case["original"]) and replay(net, case, case["reduced"])
    assert not any(replay(net, case, [s]) for s in case["reduced"])
    assert not witness(net, truth, pred, key, ("s", "h"), True, False, budget=1)["complete"]
    with pytest.raises(ValueError, match="Full witness"):
        reduce_errors(["x"], lambda _: False, 50)


def test_indeterminate_predictions_do_not_count_as_fixes():
    truth = {"a": True, "b": False, "c": False, "d": None, "e": True}
    old = {"a": False, "b": True, "c": False, "d": True, "e": False}
    new = {"a": None, "b": False, "c": True, "d": None, "e": False}
    rates = compare(truth, new)
    assert rates["false_rate"] == 0.5 and rates["missed_rate"] == 1
    assert rates["unknown_by_reference"] == dict(positive=1, negative=0, unknown=1)
    changes = transitions(truth, old, new)
    assert changes["fixed"] == ["b"] and changes["introduced"] == ["c"]
    assert changes["recurring"] == ["e"] and changes["newly_unknown"] == ["a", "d"]
    assert compare({"a": True}, {"a": None})["missed_rate"] is None


@pytest.mark.skipif(not history(DB), reason="Local development report required")
def test_saved_report_and_offline_routing():
    key = history(DB)[-1]
    saved = read_report(DB, key)
    with TestClient(create_app(DB)) as client:
        path = "/api/v1/experiments/" + key
        data = client.get(path).json()
        assert data == saved
        assert data["failures"][0]["synthetic"]
        for v in data["views"]:
            assert len(v["results"]) == 28
            for row in v["results"]:
                assert row["water"]["total"] + row["excluded"] == row["cells"]
                assert row["common"]["roads"]["total"] == row["clean_common"]["roads"]["total"]
                if row["variant"] == "clean":
                    assert len(row["samples_ms"]) == 3
                    assert row["pipeline_ms"] >= row["inference_ms"] > 0
        assert client.post(path + "/failures/0/replay").json()["reproduced"]
        assert client.post(path + "/failures/-1/replay").status_code == 404
