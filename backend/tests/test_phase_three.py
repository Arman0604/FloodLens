"""Regression fixtures are isolated from the active India study."""

import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from floodlens.api import create_app
from floodlens.db import migrate
from floodlens.graph.adapter import POLICY, PRESETS, load, resolve
from floodlens.graph.analysis import compare, describe, matrix
from floodlens.graph.routing import Alternatives, Arc, Closures, Evidence, Network, View
from floodlens.prepare import prepare

CLEAR = Evidence(Decimal(1), Decimal(0), near_mm=0)
D = "n11132408209"
H = "n7153255125"


@pytest.fixture
def toy():
    data = json.loads((Path(__file__).parent / "fixtures/toy.json").read_bytes())
    arcs = []
    rows = {}
    for r in data["roads"]:
        s = r["unit"]
        for a, b in [(r["start"], r["end"]), (r["end"], r["start"])]:
            arcs.append(
                Arc(a, b, s + a, s, 1000 * r["length_m"], group="G" if s == "bridge" else None)
            )
        rows[s] = Evidence(Decimal(1), Decimal(0), near_mm=80000) if s == "upper" else CLEAR
    return Network({a.start for a in arcs}, arcs, rows)


def test_fixture_distance_and_independent_removals(toy):
    view = View(toy)
    main = view.route("N1", "H")
    assert main.score == (0, 400000)
    alt = Alternatives(view, "N1", "H")
    second = alt.detour(main)
    assert second.score == (0, 500000)
    assert View(toy, Closures(frozenset(["upper"]))).route("N1", "H") == second
    assert view.route("N1", "H") == main
    assert view.independent("N1", "H", main) is None
    assert alt.shared(main, second)[1] == Closures(frozenset(["west", "bridge"]), frozenset(["G"]))
    zero = view.route("J", "J")
    assert zero.arcs == () and zero.score == (0, 0) and view.independent("J", "J", zero) is None


def test_fixture_proximity(toy):
    distance = View(toy, strict=True).route("N1", "H")
    view = View(toy, strict=True, objective="proximity")
    main = view.route("N1", "H")
    assert sum(toy.evidence[a.segment].near_mm for a in distance.arcs) == 80000
    assert main.score == (0, 500000)
    assert main.units.groups == distance.units.groups == {"G"}
    assert view.independent("N1", "H", main) is None


def test_fixture_access_and_second_hospital(toy):
    close = Closures(groups=frozenset(["G"]))
    origins = {k: k for k in ["N1", "N2", "N3"]}
    report = matrix(toy, close, origins, {"H": "H"}, "J", False)
    assert (report.lost_last, report.newly_isolated) == (2, 1)
    assert [(r.lost_last, r.newly_isolated) for r in report.rows] == [
        (True, False),
        (True, False),
        (False, True),
    ]
    assert report.rows[0].baseline_m == {"H": 400}
    second = matrix(toy, close, origins, {"H": "H", "H2": "A"}, "J", False)
    assert second.lost_last == 0 and second.rows[0].current_m == {"H": None, "H2": 200}


def test_fixture_parallel_oneway_and_partial_evidence():
    arcs = [
        Arc("u", "v", s, s, n)
        for n, s in enumerate(["flag", "missing", "partial", "review", "good"], 1)
    ]
    rows = {
        "flag": Evidence(Decimal(1), Decimal("1e-18")),
        "partial": Evidence(Decimal(".999"), Decimal(0)),
        "review": Evidence(Decimal(1), Decimal(0), review="tunnel"),
        "good": CLEAR,
    }
    net = Network("uvx", arcs, rows)
    assert View(net).route("u", "v").score[1] == 1
    strict = View(net, strict=True)
    assert strict.route("u", "v").arcs == (arcs[-1],)
    assert strict.route("v", "u") is None
    assert strict.excluded == {"flagged": 1, "unknown": 2, "review": 1}
    closed = Closures(frozenset(["good"]))
    assert View(net, closed, True).route("u", "v") is None
    assert View(net, Closures(frozenset(["flag"])), True).excluded["closed"] == 1
    assert net.states["flag"] == "flagged"
    report = matrix(net, closed, {"x": "x", "u": "u"}, {"H": "v"}, "v", True)
    assert (
        report.baseline_unreachable == 1 and report.lost_last == 1 and not report.rows[0].lost_last
    )
    assert View(net).reverse(["u"]) == {"u": 0}
    with pytest.raises(ValueError, match="PROXIMITY_UNAVAILABLE"):
        View(net, strict=True, objective="proximity")


def test_fixture_crossing_identity_and_third_route():
    arcs = [
        Arc("A", "B", s, s, length, group=group)
        for s, length, group in [("x", 1, "G"), ("y", 2, "G"), ("z", 3, "H")]
    ]
    net = Network("AB", arcs, {a.segment: CLEAR for a in arcs})
    view = View(net, strict=True)
    first = view.route("A", "B")
    assert view.independent("A", "B", first).arcs == (arcs[2],)
    search = Alternatives(view, "A", "B")
    shared, critical = search.shared(first, search.detour(first))
    assert shared.groups == {"G"} and not critical.groups
    assert view.route("A", "B", Closures(groups=frozenset(["G"]))).arcs == (arcs[2],)


def test_fixture_reject_invalid_or_stale(toy):
    for mm in (0, -1, 0.1):
        with pytest.raises(ValueError):
            Network("AB", [Arc("A", "B", "k", "s", mm)])
    for closed in [Closures(frozenset(["stale"])), Closures(groups=frozenset(["bad"]))]:
        with pytest.raises(ValueError):
            View(toy, closed)
    with pytest.raises(ValueError):
        Network("AB", [Arc("A", "B", "k", "s", 1), Arc("B", "A", "l", "s", 2)])
    net = Network(
        "ABC",
        [
            Arc("A", "B", "k", "s", 1, ((0, 0), (1, 1))),
            Arc("B", "C", "l", "t", 1, ((2, 2), (3, 3))),
        ],
    )
    with pytest.raises(ValueError, match="Geometry gap"):
        describe(net, View(net).route("A", "C"), "")


@pytest.fixture
def study_folder():
    with TemporaryDirectory(prefix="floodlens-routes-") as folder:
        yield Path(folder)


def test_nagaon_routes_and_versioned_cache(study_folder):
    tmp_path = study_folder
    db = tmp_path / "routes.sqlite"
    migrate(db)
    study = prepare(db)
    snap = load(db, None)
    case = resolve(snap, PRESETS["open"], POLICY)
    result = compare(case, D, H, "distance", False)
    assert compare(case, D, H, "distance", False) is result
    revised = resolve(snap, PRESETS["open"], "revised")
    assert (
        compare(revised, D, H, "distance", False).version.scenario_digest
        != result.version.scenario_digest
    )
    assert result.current.distance_m == 796.781 and result.detour.distance_m == 838.085
    assert result.flood_aware.status == "EVIDENCE_REQUIRED" and result.flood_aware.geometry is None
    reverse = {a.key: a for a in snap.network.arcs}
    path = [reverse[key] for key in result.current.directed_ids]
    line = result.current.geometry.coordinates
    assert path[0].start == study.geography.snaps[D] and path[-1].end == study.geography.snaps[H]
    assert all(a.line == tuple(line[i : i + 2]) for i, a in enumerate(path))
    assert any(snap.network.roads[a.segment].start != a.start for a in path)
    with TestClient(create_app(db)) as client:

        def route(preset="open", **params):
            return client.get(
                f"/api/v1/scenarios/{preset}/routes", params={"origin": D, "hospital": H, **params}
            )

        assert route().json() == result.model_dump(mode="json")
        planner = "/api/v1/scenarios/open"
        other = "n11132360218"
        backwards = client.get(
            planner + "/routes", params=dict(origin=H, destination=other, planner=True)
        ).json()
        assert backwards["current"]["distance_m"] == 1140.739
        assert (
            route(origin=D, hospital=other, planner=True).json()["current"]["distance_m"] == 857.708
        )
        assert (
            route(origin=other, hospital=D, planner=True).json()["current"]["distance_m"] == 853.818
        )
        assert route(origin=D, hospital=D, planner=True).status_code == 422
        assert route(origin="n1668476766", planner=True).status_code == 422
        ranked = client.post(planner + "/rank?planner=true", json={"mode": "criticality"}).json()
        assert len(ranked["ranked"]) == 5 and ranked["eligible"] == 11
        presets = client.get("/api/v1/scenarios?study_id=nagaon-v1").json()["scenarios"]
        changes = []
        for item in presets:
            if item["run_id"] or item["created_at"]:
                continue
            rows = client.get("/api/v1/scenarios/" + item["id"] + "/access?planner=true").json()[
                "scenario"
            ]["rows"]
            assert len(rows) == 11
            changes.append(tuple(row["current_m"][H] for row in rows))
        assert len(set(changes)) == 13
        # The hospital spur isolates that endpoint, not the other eleven places.
        closed = "/api/v1/scenarios/approach"
        for target, count, gain in [(H, 0, 11), ("n13457922164", 10, 1)]:
            params = dict(planner=True, destination=target, avoid_self_crossings=True)
            report = client.get(closed + "/access", params=params).json()
            ranking = client.post(closed + "/rank", params=params, json={"mode": "recovery"}).json()
            assert report["connectivity"]["destination"] == ranking["destination"] == target
            assert report["connectivity"]["reachable_pairs"] == 110
            assert report["connectivity"]["total_pairs"] == 132
            assert ranking["reachable"] == count and ranking["eligible"] == 11
            assert ranking["ranked"][0]["gain"] == gain
            rows = {r["origin"]: r for r in report["scenario"]["rows"]}
            assert len(rows) == 11 and target not in rows
            assert set(ranking["ranked"][0]["origins"]) == {
                i for i, r in rows.items() if r["lost_last"]
            }
            trip = client.get(closed + "/routes", params={**params, "origin": D}).json()["current"]
            assert trip["distance_m"] == rows[D]["current_m"][target]
            assert bool(trip["geometry"]) == (target != H)
            if target != H:
                assert ranking["ranked"][0]["origins"] == [H]
                assert rows[H]["current_m"][target] is None
            restored = client.get(planner + "/access", params=params).json()
            assert restored["connectivity"]["reachable_pairs"] == 132
        assert client.get(closed + "/access?planner=true&destination=missing").status_code == 422
        assert route("detour").json()["current"]["added_vs_baseline_m"] == 41.304
        assert route("approach").json()["current"]["status"] == "SCENARIO_DISCONNECTED"
        access = client.get("/api/v1/scenarios/approach/access").json()
        assert access["scenario"]["lost_last"] == 8 and access["strict"] is None
        for origin, reason in [("n1668476775", "INVALID_SNAP"), ("n11132330992", "BOUNDARY")]:
            payload = route(origin=origin).json()
            assert (
                payload["current"]["status"] == "OUTSIDE_COVERAGE" and reason in payload["warnings"]
            )
        assert route(origin="bad").status_code == route(objective="invalid").status_code == 422
        for key in ["graph_sha256", "scenario_digest", "study_version", "run_id", "policy_version"]:
            assert route(**{key: "stale"}).status_code == 409
        payload = route("fixture", backup=True, objective="proximity").json()
        assert payload["version"]["evidence_source"] == "synthetic"
        assert payload["flood_aware"]["near_m"] == 0 and payload["current"]["near_m"] == 80
        assert payload["backup"]["status"] == "NO_INDEPENDENT_BACKUP"
        assert route("fixture").json()["flood_aware"]["distance_m"] == 838.085
        assert route("fixture").json()["backup"]["status"] == "NOT_REQUESTED"
        filtered = route("fixture", origin="n11132397744").json()
        assert filtered["current"]["geometry"] and not filtered["flood_aware"]["geometry"]
        assert filtered["flood_aware"]["status"] == "NO_QUALIFYING_ROUTE"
        assert client.get("/api/v1/scenarios/fixture/access").json()["strict"]
        (tmp_path / "prepared" / study.id / "roads.graphml").write_bytes(b"changed")
        assert route().status_code == 409

def test_history_skips_stale_fixture(study_folder, monkeypatch):
    import floodlens.graph.scenarios as scenarios
    
    db = study_folder / "routes.sqlite"; migrate(db); prepare(db); snapshot = load(db, None); original = scenarios.resolve
    
    monkeypatch.setattr("floodlens.graph.adapter.GRAPH", "stale")
    ids = {item.id for item in scenarios.history(db, snapshot)}; assert "fixture" not in ids; assert "open" in ids