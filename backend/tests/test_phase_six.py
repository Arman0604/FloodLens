"""Phase 6 control geometries and end-to-end application on the India scene."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer

from floodlens.api import create_app
from floodlens.db import connect, migrate
from floodlens.graph.adapter import DETOUR, STUDY, load
from floodlens.graph.exposure import analyse, classify, measure, summarize
from floodlens.graph.impact import access_rows
from floodlens.graph.routing import Arc, Network
from floodlens.graph.scenarios import fetch
from floodlens.jobs import work_once
from floodlens.prepare import prepare
from floodlens.radar.grid import Grid
from floodlens.radar.process import masks
from floodlens.radar.profile import RAW


def test_grid_area_two_directions_and_facilities():
    target = Grid(width=10, height=10, transform=[10, 0, 466540, 0, -10, 2915600])
    back = Transformer.from_crs(target.crs, "EPSG:4326", always_xy=True)

    def coord(col, row):
        return back.transform(*(target.affine @ (col, row)))

    line = (coord(0, 0.5), coord(10, 0.5))
    net = Network(
        ["a", "b"],
        [
            Arc("a", "b", "ab", "road", 100000, line),
            Arc("b", "a", "ba", "road", 100000, line[::-1]),
        ],
    )

    def facility(id, col):
        return {"id": id, "geometry": {"coordinates": coord(col, 0.5)}, "properties": {"name": id}}

    points = [facility("h", 1.5), facility("h", 1.5), facility("missing", 6.5)]
    change = np.zeros((10, 10), dtype="uint8")
    change[0, :3] = 1
    change[0, 6] = 255
    data = analyse(net, target, change, points, 1)
    impact = summarize("scene", "key", data, 20)
    assert impact.possible_km2 * 1e6 == pytest.approx(300)
    assert impact.unknown_km2 == pytest.approx(0.0001)
    assert impact.possible_facilities == impact.unknown_facilities == 1
    assert impact.roads["road"].assessed_m == pytest.approx(90)
    assert impact.roads["road"].exposure == pytest.approx(1 / 3)
    assert summarize("scene", "key", data, 40).flagged_segments == 0
    change[0, 3] = 1
    change[0, 6] = 0
    result = summarize("scene", "key", analyse(net, target, change, points, 0), 20)
    assert result.flagged_segments == 1
    assert result.flagged_km == pytest.approx(0.1)
    assert result.exposed_km == pytest.approx(0.04)
    assert result.roads["road"].coverage == pytest.approx(1)


def test_unknown_boundaries_and_crossings():
    radar = np.full((2, 1, 4), -30.0)
    result, _ = masks(radar, np.array([[3, 5, 1, 0]]), np.ones((1, 4), dtype=bool), -20.0)
    change = result["new_water"]

    def road(end, kind):
        return classify(measure([(0, 0), (end, 0)], change, 10.0, kind), 20)

    assert road(2, "bridge").state == "unflagged"
    assert road(3, "bridge").state == road(3, "tunnel").state == "review"
    assert road(4, None).state == "unknown"
    assert road(4, None).coverage == 0.75
    gap = classify(measure([(3, 0), (6, 0)], change, 10, None), 20)
    assert gap.exposure is None and gap.state == "unknown"
    assert road(2.5, None).exposed_m == pytest.approx(5)


@pytest.fixture
def workspace():
    with TemporaryDirectory(prefix="floodlens-impact-") as directory:
        yield Path(directory)


def test_unknown_access_bounds(workspace):
    tmp_path = workspace
    db = tmp_path / "isolated.sqlite"
    migrate(db)
    prepare(db)
    case = fetch(db, load(db, None), "open")
    rows, network = access_rows(case, set(), set(case.net.roads))
    assert network.reachable_before > 0
    assert network.longer == network.disconnected == 0
    assert len(rows) == 8 and all(r.uncertain and r.exclude_m is None and r.include_m for r in rows)


@pytest.mark.skipif(
    not (RAW / "phase51/Assam_2022_prior.tif").exists(), reason="Local Assam rasters required"
)
def test_preview_manual_override_and_apply(workspace: Path):
    tmp_path = workspace
    db = tmp_path / "isolated.sqlite"
    migrate(db)
    prepare(db)
    with TestClient(create_app(db)) as client:
        api = "/api/v1"
        scenes = api + "/studies/" + STUDY + "/scenes"
        scene = client.post(
            scenes, data={"sample": "Nagaon_20220618", "acquired": "2022-06-18"}
        ).json()["id"]
        assert work_once(db)
        url = api + "/scenes/" + scene + "/impact"
        scenarios = api + "/scenarios"
        parent = client.post(
            scenarios, json={"study_version": STUDY, "action": "close", "unit": DETOUR}
        ).json()
        impact = client.get(url).json()
        rows = impact["roads"]
        assert len(rows) == 7527
        flagged = {s for s, r in rows.items() if r["state"] == "flagged"} - {DETOUR}
        crossings = {s for s, r in rows.items() if r["state"] == "review"} - {DETOUR}
        assert flagged and crossings
        plan = dict(
            measurement_id=impact["measurement_id"],
            parent_id=parent["id"],
            parent_digest=parent["scenario_digest"],
            exposure_pct=20,
        )
        automatic = client.post(url + "/preview", json=plan).json()
        assert set(automatic["additions"]) == flagged
        assert not crossings.intersection(automatic["additions"])
        omit, add = sorted(flagged)[0], sorted(crossings)[0]
        plan.update(omit=[omit], reviewed=[add])
        assert (
            client.post(
                url + "/apply", json={**plan, "preview_digest": automatic["preview_digest"]}
            ).status_code
            == 409
        )
        with connect(db) as c:
            assert c.execute("SELECT count(*) FROM scenarios").fetchone()[0] == 1
        proposal = client.post(url + "/preview", json=plan).json()
        saved = client.post(
            url + "/apply", json={**plan, "preview_digest": proposal["preview_digest"]}
        )
        assert saved.status_code == 201
        assert saved.json()["action"] == "impact"
        assert set(saved.json()["closed"]) == (flagged - {omit}) | {add, DETOUR}
        record = scenarios + "/" + saved.json()["id"]
        assert client.get(record + "/impact").json() == proposal
        stricter = client.get(url + "?exposure_pct=40").json()
        assert stricter["measurement_id"] == impact["measurement_id"]
        strict_ids = {key for key, road in stricter["roads"].items() if road["state"] == "flagged"}
        loose_ids = {key for key, road in impact["roads"].items() if road["state"] == "flagged"}
        assert strict_ids < loose_ids
        assert set(impact["threshold_changes"]) == loose_ids - strict_ids
        assert stricter["threshold_changes"] == impact["threshold_changes"]
        strict_plan = {**plan, "exposure_pct": 40, "omit": [], "reviewed": []}
        strict_preview = client.post(url + "/preview", json=strict_plan).json()
        assert set(strict_preview["additions"]) == strict_ids - {DETOUR}
        broad, narrow = automatic["network"], strict_preview["network"]
        assert broad["reachable_before"] == narrow["reachable_before"]
        assert broad["disconnected"] >= narrow["disconnected"]
        assert broad["longer"] + broad["disconnected"] > narrow["longer"] + narrow["disconnected"]
        assert client.get(record).json() == saved.json()
        assert client.get(scenarios + "/" + parent["id"]).json()["closed"] == [DETOUR]
        mask = tmp_path / "scenes" / scene / "1" / "new_water.tif"
        mask.write_bytes(b"invalid")
        assert client.get(url).status_code == 409
