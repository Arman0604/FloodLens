"""Scenario history and independent intervention scores."""

import json
import sqlite3
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from floodlens.api import create_app
from floodlens.db import connect, migrate
from floodlens.graph.adapter import CUT, DETOUR, GRAPH, STUDY
from floodlens.graph.ranking import score, units_for
from floodlens.graph.routing import Arc, Closures, Network, View
from floodlens.graph.scenarios import canonical, expand
from floodlens.jobs import work_once
from floodlens.prepare import prepare


def fixture():
    data = json.loads((Path(__file__).parent / "fixtures/toy.json").read_bytes())
    arcs = []
    for road in data["roads"]:
        a, b = road["start"], road["end"]
        s = road["unit"]
        for u, v in [(a, b), (b, a)]:
            arcs.append(Arc(u, v, s + u, s, road["length_m"] * 1000))
    return Network({a.start for a in arcs}, arcs)


def test_criticality_and_marginal_recovery():
    net = fixture()
    origins = {o: o for o in ("N1", "N2", "N3")}

    def ranked(*ids):
        return [
            (r.unit, r.gain, r.origins)
            for r in score(
                net, frozenset(ids), "recovery" if ids else "criticality", origins, {"H"}
            )[1]
        ]

    assert ranked()[0] == ("bridge", 2, ["N1", "N2"])
    assert ranked("bridge", "clinic") == [("bridge", 2, ["N1", "N2"]), ("clinic", 1, ["N3"])]
    assert ranked("west", "bridge") == [("bridge", 1, ["N2"]), ("west", 0, [])]
    assert ranked("west") == [("west", 1, ["N1"])]
    assert ranked("upper") == [("upper", 0, [])]
    assert ranked("bridge", "west", "north") == [
        ("bridge", 0, []),
        ("north", 0, []),
        ("west", 0, []),
    ]


def test_grouped_crossing_and_serial_closures():
    arcs = [
        Arc("O", "A", "x", "left", 1, group="G"),
        Arc("O", "A", "y", "right", 2, group="G"),
        Arc("A", "H", "z", "end", 1),
    ]
    net = Network("OAH", arcs)
    assert {canonical(net, s) for s in ["left", "right", "group:G"]} == {"group:G"}
    assert expand(net, {"group:G"}) == ("left", "right")
    assert len(units_for(net)) == 2
    assert View(net, Closures(groups=frozenset(["G"]))).route("O", "H") is None
    assert View(net).route("O", "H").score == (0, 2)
    closed = frozenset(["group:G", "end"])
    assert [row.gain for row in score(net, closed, "recovery", {"place": "O"}, {"H"})[1]] == [0, 0]
    assert score(net, frozenset(), "criticality", {"place": "O"}, {"H"})[0] == 1


def test_batch_scores_agree_with_individual_directed_searches():
    # Parallel carriageways, two hospitals, a one-way cycle and a disconnected origin.
    edges = [
        ("a", "b", "r1", "G"),
        ("a", "b", "r2", "G"),
        ("b", "c", "r3", None),
        ("c", "b", "r4", None),
        ("a", "d", "r5", None),
        ("c", "a", "r6", None),
    ]
    net = Network("abcdx", [Arc(a, b, k, k, 10, group=g) for a, b, k, g in edges])
    origins = {"place": "a", "other": "a", "remote": "x", "third": "b"}
    hospitals = {"c", "d"}
    units = units_for(net)

    def reach(ids):
        nodes = View(net, Closures(frozenset(expand(net, ids)))).reverse(hospitals)
        return {o for o, n in origins.items() if n in nodes}

    for size in range(len(units) + 1):
        for ids in combinations(units, size):
            base = set(ids)
            before = reach(base)
            for mode, choices in [("criticality", units - base), ("recovery", base)]:
                count, rows = score(net, frozenset(base), mode, origins, hospitals)
                assert count == len(before)
                expected = []
                for unit in choices:
                    affected = sorted(before ^ reach(base ^ {unit}))
                    expected.append((unit, len(affected), affected))
                assert [(r.unit, r.gain, r.origins) for r in rows] == sorted(
                    expected, key=lambda item: (-item[1], item[0])
                )


def test_nagaon_saves_replays_and_queues():
    with TemporaryDirectory(prefix="floodlens-scenarios-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        base = "/api/v1/scenarios"

        def save(parent, action, **fields):
            response = client.post(
                base,
                json=dict(
                    study_version=STUDY,
                    parent_id=parent,
                    action=action,
                    graph_sha256=GRAPH,
                    **fields,
                ),
            )
            assert response.status_code == 201, response.text
            return response.json()

        def access(id):
            return client.get(f"{base}/{id}/access").json()

        def routes(id):
            return client.get(f"{base}/{id}/routes?origin=n11132408209&hospital=n7153255125").json()

        def recover(id):
            return client.post(f"{base}/{id}/rank", json={"mode": "recovery"}).json()["ranked"]

        with TestClient(create_app(db)) as client:
            original = routes("open")
            a = save("open", "close", unit=CUT)
            assert access(a["id"])["scenario"]["lost_last"] == 8
            assert access(a["id"])["scenario"]["newly_isolated"] == 0
            assert routes(a["id"])["current"]["geometry"] is None
            assert routes(a["parent_id"]) == original
            assert recover(a["id"])[0]["gain"] == 8
            b = save(a["id"], "close", unit="w1082320811.1.9919169683-9919169684")
            assert [r["gain"] for r in recover(b["id"])] == [0, 0]
            c = save(b["id"], "reopen", unit=CUT)
            assert recover(c["id"])[0]["gain"] == 8
            reset = save(c["id"], "reset")
            assert not reset["closed"] and routes(reset["id"])["current"] == original["current"]
            named = save(c["id"], "save", label="Saved hospital cut")
            assert named["closed"] == c["closed"]
            duplicate = save(None, "snapshot", closed_units=[DETOUR, CUT, DETOUR], seed=42)
            assert duplicate["closed_units"] == sorted([CUT, DETOUR]) and duplicate["seed"] == 42
            assert len(duplicate["requested_units"]) == 3
            fixture_edit = save("fixture", "close", unit=DETOUR)
            assert fixture_edit["label"].startswith("Fixture")
            re = save(fixture_edit["id"], "reopen", unit=DETOUR)
            assert routes(re["id"])["current"]["evidence"]["flagged"] == 1
            for fields, expected in [
                ({"closed_units": ["stale"]}, 422),
                ({"graph_sha256": "bad"}, 409),
                ({"parent_digest": "bad"}, 409),
                ({"run_id": "fixture-flag-v1"}, 409),
            ]:
                assert (
                    client.post(
                        base, json={"study_version": STUDY, "closed_units": [], **fields}
                    ).status_code
                    == expected
                )
            with pytest.raises(sqlite3.IntegrityError), connect(db, write=True) as conn:
                conn.execute("UPDATE scenarios SET snapshot='{}'")
            job = client.post(base + "/open/rank", json={"mode": "criticality"})
            assert job.status_code == 202
            uid = job.json()["id"]
            assert (
                client.post(base + "/open/rank", json={"mode": "criticality"}).json()["id"] == uid
            )
            assert work_once(db)
            assert client.get("/api/v1/jobs/" + uid).json()["state"] == "succeeded"
            ranked = client.get(base + "/open/rank/" + uid).json()
            assert ranked["eligible"] == 8 and len(ranked["ranked"]) == 7527
            assert ranked["ranked"][0]["gain"] == 8 and len(ranked["ranked"][0]["origins"]) == 8
            assert client.get(base + "/approach/rank/" + uid).status_code == 404
        migrate(db)
        with TestClient(create_app(db)) as client:
            assert client.get(base + "/" + a["id"]).json() == a
            assert routes("open") == original
            assert access(named["id"])["scenario"]["lost_last"] == 8
            assert (
                client.get(
                    base + "/" + b["id"] + "?scenario_digest=" + a["scenario_digest"]
                ).status_code
                == 409
            )
            catalog = client.get(base + "?study_id=nagaon-v1").json()
            assert next(s for s in catalog["scenarios"] if s["created_at"]) == re
