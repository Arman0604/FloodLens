"""Boundary geometry, deterministic sampling and offline Nagaon replay."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
from fastapi.testclient import TestClient
from shapely import LineString

from floodlens.api import create_app
from floodlens.db import migrate
from floodlens.graph.adapter import GRAPH, STUDY
from floodlens.graph.disruptions import Bundle, Generate, edges, select, signature
from floodlens.jobs import work_once
from floodlens.prepare import prepare
from floodlens.radar.grid import Grid
from floodlens.radar.profile import RAW


def test_boundary_and_pairs():
    grid = Grid(width=3, height=2, transform=[10, 0, 10, 0, -10, 20])
    mask = np.array([[1, 0, 255], [1, 255, 0]], dtype="uint8")
    assert [x.bounds for x in edges(mask, grid)] == [(20, 10, 20, 20)]
    assert not len(edges(np.ones_like(mask), grid))
    roads = {str(x): LineString([(x, 0), (x, 10)]) for x in [0, 10, 100, 110, 300]}
    plan = Generate(
        parent_id="open", parent_digest="0" * 64, graph_sha256=GRAPH, seed=42, radius_m=10, limit=8
    )
    result = select(roads, plan)
    assert result == select(dict(reversed(list(roads.items()))), plan)
    assert result != select(roads, plan.model_copy(update={"seed": 10}))
    assert sorted(r for r in result if len(r) == 2) == [["0", "10"], ["100", "110"]]
    assert len(result) == 7 and not select({}, plan)


@pytest.mark.skipif(
    not (RAW / "phase51/Assam_2022_prior.tif").exists(), reason="Local Nagaon data required"
)
def test_saved_disruptions_offline():
    with TemporaryDirectory(prefix="floodlens-disruptions-") as directory:
        db = Path(directory) / "test.sqlite"
        migrate(db)
        prepare(db)
        root = "/api/v1"
        with TestClient(create_app(db)) as api:
            job = api.post(
                root + f"/studies/{STUDY}/scenes",
                data=dict(sample="Nagaon_20220618", acquired="2022-06-18"),
            ).json()
            assert work_once(db)
            url = root + "/scenes/" + job["id"]
            parent = api.get(root + "/scenarios/detour").json()
            params = dict(
                parent_id="detour",
                parent_digest=parent["scenario_digest"],
                graph_sha256=GRAPH,
                limit=4,
                radius_m=50,
                seed=42,
            )
            assert api.post(url + "/generate", json={**params, "limit": 21}).status_code == 422
            res = api.post(url + "/generate", json=params)
            assert res.status_code == 200, res.text
            data = res.json()
            assert data == api.post(url + "/generate", json=params).json()
            assert api.get(root + "/scenarios/detour").json() == parent
            live = api.post(url + "/generate?planner=true", json={**params, "radius_m": 500}).json()
            assert len(live["baseline"]) == 11

            def distances(points):
                return tuple(p["distance_m"] for p in points.values())

            outcomes = {distances(row["access"]) for row in live["scenarios"]}
            assert len(outcomes) == len(live["scenarios"]) > 1
            assert distances(live["baseline"]) not in outcomes
            assert api.post(root + "/disruptions/replay", json=live).json() == live
            for objective in ("distance", "proximity"):
                routes = api.get(
                    root + "/scenarios/open/routes",
                    params=dict(
                        planner=True,
                        origin="n11132360218",
                        destination="n11132408209",
                        scene_id=job["id"],
                        objective=objective,
                        backup=True,
                    ),
                ).json()
                assert routes["version"]["evidence_source"] == "radar"
                assert routes["version"]["band_complete"] == (objective == "proximity")
                for kind in ("current", "flood_aware", "detour"):
                    assert routes[kind]["geometry"]
                assert not routes["flood_aware"]["evidence"].get("flagged")
                assert not routes["detour"]["evidence"].get("flagged")
            assert data["pre_existing"] == parent["closed_units"]
            assert len(data["scenarios"]) == 4
            impact = api.get(url + "/impact").json()
            ids = data["candidates"]
            assert ids == sorted(set(ids) - set(parent["closed_units"]))
            assert all(
                impact["roads"][s]["coverage"] >= 0.8 and not impact["roads"][s]["crossing"]
                for s in ids
            )
            assert data["review_crossings"] and not set(data["review_crossings"]) & set(ids)
            assert [len(c["selected"]) for c in data["scenarios"]] == [1, 2, 1, 2]
            assert len(api.get(url + "/disruptions?parent_id=detour&planner=true").json()) == 1
        migrate(db)
        with TestClient(create_app(db)) as api:
            replay = root + "/disruptions/replay"
            assert api.post(replay, json=data).json() == data
            assert api.get(root + "/disruptions/" + data["checksum"]).json() == data
            sim = data["scenarios"][1]
            saved = api.get(root + "/scenarios/" + sim["scenario_id"]).json()
            assert saved["closed_units"] == sorted(parent["closed_units"] + sim["selected"])
            assert saved["scenario_digest"] == sim["scenario_digest"]
            child = api.post(
                root + "/scenarios",
                json=dict(
                    study_version=STUDY,
                    action="save",
                    parent_id=saved["id"],
                    parent_digest=saved["scenario_digest"],
                ),
            ).json()
            assert child["parent_id"] == saved["id"] and child["closed"] == saved["closed"]
            altered = Bundle.model_validate(data)
            altered.assets["../unknown"] = "bad"
            altered.checksum = signature(altered)
            assert api.post(replay, json=altered.model_dump()).status_code == 409
            second = api.post(
                root + f"/studies/{STUDY}/scenes",
                data=dict(sample="Nagaon_20220618", acquired="2022-06-18"),
            ).json()
            assert work_once(db) and second["id"] != job["id"]
            transfer = api.post(replay, params={"scene_id": second["id"]}, json=data)
            assert transfer.status_code == 200, transfer.text
            assert transfer.json()["run_id"] == second["id"]
            assert transfer.json()["scenarios"][1]["selected"] == sim["selected"]
            assert transfer.json()["scenarios"][1]["access"] == sim["access"]
            data["parameters"]["graph_sha256"] = "0" * 64
            reply = api.post(replay, json=data)
            assert reply.status_code == 409 and reply.json()["field"] == "graph_sha256"
