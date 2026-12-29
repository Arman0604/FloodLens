"""Quadrant partitioning, region-scoped road exposure, and hospital outside-state checks."""

from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import networkx as nx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer

from floodlens.api import create_app
from floodlens.db import migrate
from floodlens.graph.adapter import (
    POLICY,
    PRESET_REGIONS,
    PRESETS,
    STUDY,
    load,
    planner_snapshot,
    resolve,
)
from floodlens.graph.analysis import compare, with_radar
from floodlens.graph.exposure import analyse, summarize
from floodlens.graph.routing import Arc, Evidence, Network, View
from floodlens.jobs import work_once
from floodlens.prepare import prepare
from floodlens.radar.grid import Grid
from floodlens.radar.profile import (
    RAW,
    bounds_overlap,
    region_bounds,
    region_catalog,
    region_inside,
)


def test_quadrants_partition_study_bounds_without_overlap():
    bounds = (92.665, 26.262427, 92.7693787, 26.36)
    catalog = region_catalog(bounds)
    assert [r.id for r in catalog] == ["full", "nw", "ne", "sw", "se"]
    xs = np.linspace(bounds[0], bounds[2] - 1e-6, 40)
    ys = np.linspace(bounds[1], bounds[3] - 1e-6, 40)
    lon, lat = np.meshgrid(xs, ys)
    full = region_inside(lon, lat, bounds, "full")
    parts = [region_inside(lon, lat, bounds, r) for r in ("nw", "ne", "sw", "se")]
    assert int(full.sum()) == sum(int(p.sum()) for p in parts)
    assert np.array_equal(np.logical_or.reduce(parts), full)
    for i, a in enumerate(("nw", "ne", "sw", "se")):
        for b in ("nw", "ne", "sw", "se")[i + 1 :]:
            assert not bounds_overlap(region_bounds(bounds, a), region_bounds(bounds, b))


def test_region_scoped_exposure_and_outside_facilities():
    target = Grid(width=10, height=10, transform=[10, 0, 466540, 0, -10, 2915600])
    back = Transformer.from_crs(target.crs, "EPSG:4326", always_xy=True)

    def coord(col, row):
        return back.transform(*(target.affine @ (col, row)))

    west, south = coord(0, 10)
    east, north = coord(10, 0)
    study_bounds = (west, south, east, north)

    # Road in NW (top-left) and road completely in SE (bottom-right).
    nw_line = (coord(0.5, 1.5), coord(4.5, 1.5))
    se_line = (coord(6.0, 8.5), coord(9.0, 8.5))
    # Road crossing the horizontal middle line from NW into SW.
    cross_line = (coord(1.5, 2.0), coord(1.5, 8.0))
    net = Network(
        ["a", "b", "c", "d", "e", "f"],
        [
            Arc("a", "b", "ab", "r_nw", 40000, nw_line),
            Arc("c", "d", "cd", "r_se", 30000, se_line),
            Arc("e", "f", "ef", "r_cross", 60000, cross_line),
        ],
    )
    points = [
        {"id": "h_nw", "geometry": {"coordinates": coord(2.0, 2.0)}, "properties": {"name": "NW"}},
        {"id": "h_se", "geometry": {"coordinates": coord(8.0, 8.0)}, "properties": {"name": "SE"}},
    ]
    mask = np.full((10, 10), 255, dtype="uint8")
    mask[:5, :5] = 0
    mask[1, 1:3] = 1  # 20 m of water on r_nw

    data = analyse(net, target, mask, points, 0, region="nw", study_bounds=study_bounds)
    impact = summarize(
        "scene", "key", data, 20, region="nw", region_bounds=region_bounds(study_bounds, "nw")
    )
    assert impact.roads["r_se"].state == "outside"
    assert impact.roads["r_nw"].state == "flagged"
    assert impact.roads["r_cross"].state == "unflagged"
    assert impact.roads["r_cross"].coverage == pytest.approx(1.0)
    assert impact.outside_segments == 1
    assert impact.unknown_segments == 0
    assert impact.unknown_km == pytest.approx(0.0)
    assert impact.possible_facilities == 0
    assert impact.unknown_facilities == 0
    assert impact.outside_facilities == 1
    assert {f.id: f.state for f in impact.facilities} == {"h_nw": "unflagged", "h_se": "outside"}


@pytest.mark.skipif(
    not (RAW / "phase51/Assam_2022_prior.tif").exists(), reason="Local Assam rasters required"
)
def test_quadrant_runs_sum_to_full_scene():
    with TemporaryDirectory(prefix="floodlens-regions-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            url = "/api/v1/studies/" + STUDY + "/scenes"
            inventory = client.get(url).json()
            assert [r["id"] for r in inventory["regions"]] == ["full", "nw", "ne", "sw", "se"]

            # Reject a partial south-east tile requested for the north-west quadrant.
            bad = client.post(
                url,
                data={"sample": "India_285297", "acquired": "2016-08-12", "region": "nw"},
            )
            assert bad.status_code == 422 and bad.json()["code"] == "no_overlap"

            ids = {}
            for region in ("full", "nw", "ne", "sw", "se"):
                reply = client.post(
                    url,
                    data={"sample": "Nagaon_20160812", "acquired": "2016-08-12", "region": region},
                )
                assert reply.status_code == 202, reply.text
                ids[region] = reply.json()["id"]
                assert work_once(db)

            reports = {r: client.get(f"/api/v1/scenes/{uid}").json() for r, uid in ids.items()}
            impacts = {
                r: client.get(f"/api/v1/scenes/{uid}/impact?exposure_pct=20").json()
                for r, uid in ids.items()
            }
            for field in (
                "study_cells",
                "radar_cells",
                "assessed_cells",
                "water_cells",
                "new_water_cells",
                "unknown_cells",
            ):
                assert reports["full"][field] == sum(
                    reports[q][field] for q in ("nw", "ne", "sw", "se")
                )

            assert impacts["full"]["possible_km2"] == pytest.approx(
                sum(impacts[q]["possible_km2"] for q in ("nw", "ne", "sw", "se"))
            )
            assert impacts["full"]["unknown_km2"] == pytest.approx(
                sum(impacts[q]["unknown_km2"] for q in ("nw", "ne", "sw", "se"))
            )
            assert reports["nw"]["hospital_radar"] is True
            assert reports["se"]["hospital_radar"] is None
            assert impacts["nw"]["outside_segments"] > 0
            assert impacts["se"]["outside_facilities"] == 1
            # Quadrant road lengths only include roads inside that quadrant and sum to the whole network.
            quad_totals = [
                impacts[q]["assessed_km"] + impacts[q]["unknown_km"]
                for q in ("nw", "ne", "sw", "se")
            ]
            full_total = impacts["full"]["assessed_km"] + impacts["full"]["unknown_km"]
            assert all(0 < total < full_total for total in quad_totals)
            assert sum(quad_totals) == pytest.approx(full_total, abs=0.5)
            assert impacts["nw"]["unknown_km"] <= impacts["full"]["unknown_km"] + 0.01


def test_every_quadrant_has_exactly_three_linked_routable_places():
    with TemporaryDirectory(prefix="floodlens-places-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            catalog = client.get("/api/v1/scenarios?study_id=" + STUDY).json()
            origins = catalog["origins"]
            hospitals = catalog["hospitals"]
            all_places = origins + hospitals
            assert len(origins) == 11 and len(hospitals) == 1 and len(all_places) == 12
            assert len({p["node"] for p in all_places}) == 12
            bounds = (92.665, 26.262427, 92.7693787, 26.36)
            for q in ("nw", "ne", "sw", "se"):
                members = [p for p in all_places if p["region"] == q]
                assert len(members) == 3, (q, members)
                for p in members:
                    assert p["node"] and p["lon"] is not None and p["lat"] is not None
                    assert p["offset_m"] is not None and p["offset_m"] <= 100
                    assert region_inside(p["lon"], p["lat"], bounds, q)
            # Confirm all 12x11 = 132 directed pairs match independent NetworkX shortest paths.
            snap = planner_snapshot(load(db, None))
            net = resolve(snap, PRESETS["open"], POLICY).net
            view = View(net)
            gt_graph = nx.DiGraph()
            for a in net.arcs:
                if not gt_graph.has_edge(a.start, a.end) or a.mm < gt_graph[a.start][a.end]["mm"]:
                    gt_graph.add_edge(a.start, a.end, mm=a.mm)
            for u in all_places:
                for v in all_places:
                    if u["id"] == v["id"]:
                        continue
                    path = view.route(u["node"], v["node"])
                    gt = nx.shortest_path_length(gt_graph, u["node"], v["node"], weight="mm")
                    assert path is not None and path.score[1] == gt, (u["name"], v["name"])


def test_dry_crossing_has_zero_risk_and_unresolved_uses_full_length():
    net = Network(
        ["a", "b", "c"],
        [
            Arc("a", "b", "ab", "dry_br", 100_000, review="bridge"),
            Arc("a", "c", "ac", "wet_br", 100_000, review="bridge"),
            Arc("c", "b", "cb", "unk_br", 100_000, review="bridge"),
        ],
        {
            "dry_br": Evidence(Decimal("1"), Decimal("0"), total_coverage=Decimal("1")),
            "wet_br": Evidence(Decimal("1"), Decimal("5"), total_coverage=Decimal("1")),
            "unk_br": Evidence(Decimal("1"), Decimal("0"), total_coverage=Decimal("0.5")),
        },
    )
    risk = View(net, strict=False, radar=True, minimize_risk=True)
    assert risk.risk["dry_br"] == 0
    assert risk.route("a", "c") is None
    assert risk.risk["unk_br"] == 100_000
    assert risk.route("a", "b").score == (0, 100_000)


def test_untagged_water_crossing_avoided_for_tagged_bridge():
    net = Network(
        ["a", "b", "c"],
        [
            Arc("a", "b", "ab", "untagged_river", 50_000, water_crossing=True),
            Arc("a", "c", "ac", "approach", 40_000),
            Arc("c", "b", "cb", "tagged_bridge", 60_000, review="bridge"),
        ],
        {
            "untagged_river": Evidence(Decimal("1"), Decimal("0"), total_coverage=Decimal("1")),
            "approach": Evidence(Decimal("1"), Decimal("0"), total_coverage=Decimal("1")),
            "tagged_bridge": Evidence(Decimal("1"), Decimal("0"), total_coverage=Decimal("1")),
        },
    )
    strict = View(net, strict=True, radar=True)
    assert [a.segment for a in strict.route("a", "b").arcs] == ["approach", "tagged_bridge"]
    safe = View(net, strict=False, radar=True, minimize_risk=True)
    assert [a.segment for a in safe.route("a", "b").arcs] == ["approach", "tagged_bridge"]


@pytest.mark.skipif(
    not (RAW / "phase51/Assam_2022_prior.tif").exists(), reason="Local Assam rasters required"
)
def test_radar_12x12_shortest_flood_aware_and_safest_match_ground_truth():
    with TemporaryDirectory(prefix="floodlens-12x12-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            url = "/api/v1/studies/" + STUDY + "/scenes"
            uid_full = client.post(
                url,
                data={"sample": "Nagaon_20160812", "acquired": "2016-08-12", "region": "full"},
            ).json()["id"]
            assert work_once(db)
            uid_nw = client.post(
                url,
                data={"sample": "Nagaon_20160812", "acquired": "2016-08-12", "region": "nw"},
            ).json()["id"]
            assert work_once(db)

        snap = planner_snapshot(load(db, None))
        case_open = resolve(snap, PRESETS["open"], POLICY)
        all_ids = [*snap.origins, *snap.hospitals]
        assert len(all_ids) == 12
        places = {**snap.origins, **snap.hospitals}
        # Larger than any simple path, so reference uncertainty always ranks first.
        scale = 1 + sum(a.mm for a in case_open.net.roads.values())
        for uid in (uid_full, uid_nw):
            case_r = with_radar(db, uid, case_open, False)
            net = case_r.net
            v_cur = View(net)
            v_fa = View(net, strict=True, radar=True)
            safest = View(net, strict=True, radar=True, minimize_risk=True)
            g_fa = nx.MultiDiGraph()
            g_safe = nx.MultiDiGraph()
            for graph in (g_fa, g_safe):
                graph.add_nodes_from(net.nodes)
            for a in net.arcs:
                ev = net.evidence[a.segment]
                if a.water_crossing or ev.flagged:
                    continue
                g_fa.add_edge(a.start, a.end, mm=a.mm)
                if ev.overlap or ev.water_hazard or not ev.radar_complete:
                    continue
                cov = ev.total_coverage if ev.total_coverage is not None else ev.coverage
                risk = a.mm if a.review and cov < 1 else round(a.mm * (1 - float(cov)))
                g_safe.add_edge(a.start, a.end, cost=risk * scale + a.mm)

            for u in all_ids:
                un = places[u].node
                flood_dist = nx.single_source_dijkstra_path_length(g_fa, un, weight="mm")
                safe_dist = nx.single_source_dijkstra_path_length(g_safe, un, weight="cost")
                for v in all_ids:
                    if u == v:
                        continue
                    vn = places[v].node
                    assert v_cur.route(un, vn) is not None
                    pf = v_fa.route(un, vn)
                    assert (pf.score[1] if pf else None) == flood_dist.get(vn)
                    ps = safest.route(un, vn)
                    if vn not in safe_dist:
                        assert ps is None
                    else:
                        assert ps and ps.score == divmod(safe_dist[vn], scale)
                        assert all(not a.water_crossing for a in ps.arcs)
                        assert all(net.evidence[a.segment].overlap == 0 for a in ps.arcs)

            res = compare(case_r, "n7153255040", "n7153255116", "distance", False)
            assert res.current.status == "FOUND"
            assert res.detour.status == "NO_DRY_ROUTE"
            assert res.detour.geometry is None and not res.detour.segment_ids
            dry = compare(case_r, "n11132408209", "n11132360218", "distance", False)
            assert dry.detour.status == "FOUND" and dry.detour.exposed_m == 0
            if uid == uid_full:
                assert res.flood_aware.status == "NO_QUALIFYING_ROUTE"
            else:
                dk = compare(case_r, "n11132408209", "n7153255040", "distance", False)
                assert "w538069843.7.5208965411-5208965414" not in dk.flood_aware.segment_ids
                assert "w1136477563.0.10594321213-10594321214" in dk.flood_aware.segment_ids


@pytest.mark.parametrize("issue", ["untagged", "partial", "reference", "unobserved", "flagged"])
def test_safest_never_falls_back_to_an_unsafe_segment(issue):
    ev = Evidence(
        Decimal(1),
        Decimal("0.01") if issue == "partial" else Decimal(0),
        flagged=issue == "flagged",
        water_hazard=issue == "reference",
        radar_complete=issue != "unobserved",
    )
    direct = Arc("a", "b", "ab", "only", 100_000, water_crossing=issue == "untagged")
    net = Network(["a", "b"], [direct], {"only": ev})
    net.states["only"] = "clear"  # Below the Impact threshold.
    assert View(net).route("a", "b")
    for strict in (True, False):
        assert View(net, strict=strict, radar=True, minimize_risk=True).route("a", "b") is None


@pytest.mark.skipif(
    not (RAW / "phase51/Assam_2022_prior.tif").exists(), reason="Local Assam rasters required"
)
def test_quadrant_disruptions_scope_candidates_and_access_tables():
    with TemporaryDirectory(prefix="floodlens-q-disruptions-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            url = "/api/v1/studies/" + STUDY + "/scenes"
            uid_se = client.post(
                url,
                data={"sample": "Nagaon_20160812", "acquired": "2016-08-12", "region": "se"},
            ).json()["id"]
            assert work_once(db)

            parent = client.get("/api/v1/scenarios/open").json()
            impact = client.get(f"/api/v1/scenes/{uid_se}/impact?exposure_pct=20").json()
            catalog = client.get("/api/v1/scenarios?study_id=" + STUDY).json()
            se_ids = {o["id"] for o in catalog["origins"] if o["region"] == "se"}
            assert len(se_ids) == 3

            batch = client.post(
                f"/api/v1/scenes/{uid_se}/generate?planner=true",
                json={
                    "parent_id": "open",
                    "parent_digest": parent["scenario_digest"],
                    "graph_sha256": parent["graph_sha256"],
                    "radius_m": 500,
                    "seed": 42,
                    "limit": 6,
                },
            )
            assert batch.status_code == 200, batch.text
            data = batch.json()
            assert set(data["baseline"]) == se_ids
            assert all(impact["roads"][u]["state"] != "outside" for u in data["candidates"])
            for sim in data["scenarios"]:
                assert set(sim["access"]) == se_ids
                assert any(
                    sim["access"][k]["distance_m"] != data["baseline"][k]["distance_m"]
                    for k in se_ids
                )
            assert (
                client.post(
                    f"/api/v1/disruptions/replay?scene_id={uid_se}", json=data
                ).json()
                == data
            )


def test_quadrant_closure_presets_cover_all_regions():
    with TemporaryDirectory(prefix="floodlens-q-presets-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            catalog = client.get("/api/v1/scenarios?study_id=" + STUDY).json()
            presets = [s for s in catalog["scenarios"] if not s["run_id"] and not s["created_at"]]
            ids = {s["id"] for s in presets}
            assert "open" in ids
            assert "haibargaon" not in ids and "panigaon" not in ids
            by_region: dict[str, list[str]] = {q: [] for q in ("nw", "ne", "sw", "se")}
            for s in presets:
                if s["id"] == "open":
                    assert s["region"] is None
                    continue
                assert s["region"] == PRESET_REGIONS[s["id"]]
                by_region[s["region"]].append(s["id"])
            assert all(len(v) == 3 for v in by_region.values()), by_region

            hosp = catalog["hospitals"][0]["id"]
            seen_vectors = set()
            for s in presets:
                acc = client.get(f"/api/v1/scenarios/{s['id']}/access?planner=true").json()
                rows = acc["scenario"]["rows"]
                assert len(rows) == 11
                seen_vectors.add(tuple(r["current_m"][hosp] for r in rows))
                if s["id"] == "open":
                    continue
                closed = set(s["closed"])
                # Verify shortest route avoids the closed road for every affected origin.
                for r in rows:
                    if r["current_m"][hosp] == r["baseline_m"][hosp]:
                        continue
                    res = client.get(
                        f"/api/v1/scenarios/{s['id']}/routes",
                        params={
                            "origin": r["origin"],
                            "destination": hosp,
                            "planner": "true",
                        },
                    ).json()
                    if r["current_m"][hosp] is None:
                        assert res["current"]["status"] == "SCENARIO_DISCONNECTED"
                    else:
                        assert res["current"]["status"] == "FOUND"
                        assert closed.isdisjoint(res["current"]["segment_ids"])
            assert len(seen_vectors) == 13


def test_access_preview_computes_without_persisting_and_validates():
    with TemporaryDirectory(prefix="floodlens-access-preview-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            catalog = client.get("/api/v1/scenarios?study_id=" + STUDY).json()
            before_count = len(catalog["scenarios"])
            open_s = next(s for s in catalog["scenarios"] if s["id"] == "open")
            hosp = catalog["hospitals"][0]["id"]
            seg = "w1467267295.3.13457922088-13457922164"  # SE East Junction link

            # Preview matches the saved se_east preset exactly without creating any DB row.
            preview = client.post(
                "/api/v1/scenarios/open/access/preview",
                params={"planner": "true", "scenario_digest": open_s["scenario_digest"]},
                json={"closed_units": [seg]},
            )
            assert preview.status_code == 200, preview.text
            preset = client.get("/api/v1/scenarios/se_east/access?planner=true").json()
            assert preview.json()["scenario"] == preset["scenario"]

            # Merging with a non-open parent keeps inherited closures intact.
            detour_s = next(s for s in catalog["scenarios"] if s["id"] == "detour")
            merged = client.post(
                "/api/v1/scenarios/detour/access/preview",
                params={"planner": "true", "scenario_digest": detour_s["scenario_digest"]},
                json={"closed_units": [seg]},
            )
            assert merged.status_code == 200, merged.text
            rows = {r["origin"]: r for r in merged.json()["scenario"]["rows"]}
            assert rows["n11132408209"]["current_m"][hosp] > rows["n11132408209"]["baseline_m"][hosp]
            assert (
                rows["n13457922164"]["current_m"][hosp] > rows["n13457922164"]["baseline_m"][hosp]
            )

            # Invalid segment returns 422.
            bad = client.post(
                "/api/v1/scenarios/open/access/preview",
                params={"planner": "true", "scenario_digest": open_s["scenario_digest"]},
                json={"closed_units": ["not-a-real-segment"]},
            )
            assert bad.status_code == 422

            # No new scenario row was persisted.
            after_count = len(client.get("/api/v1/scenarios?study_id=" + STUDY).json()["scenarios"])
            assert after_count == before_count


def test_critical_roads_remain_available_when_destination_is_cut_off():
    with TemporaryDirectory(prefix="floodlens-rank-fallback-") as folder:
        db = Path(folder) / "test.sqlite"
        migrate(db)
        prepare(db)
        with TestClient(create_app(db)) as client:
            # Close the hospital link, leaving 0 routes to B.P. Civil Hospital.
            ranked = client.post(
                "/api/v1/scenarios/approach/rank",
                params={"planner": "true", "destination": "n7153255125"},
                json={"mode": "criticality"},
            )
            assert ranked.status_code == 200, ranked.text
            body = ranked.json()
            assert body["reachable"] == 0
            assert len(body["ranked"]) == 5
            closed = set(client.get("/api/v1/scenarios/approach").json()["closed"])
            assert all(row["unit"] not in closed for row in body["ranked"])
            assert any(row["gain"] > 0 for row in body["ranked"])
