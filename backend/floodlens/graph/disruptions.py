"""Deterministic boundary disruption experiments on the Nagaon metric change grid."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
import shapely
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from pyproj import Transformer

from ..db import connect, digest
from ..radar.api import published
from ..radar.grid import Grid
from ..radar.profile import WARNING, InvalidScene, local_env
from .adapter import GRAPH, POLICY, STUDY, Scenario, planner_snapshot, resolve
from .analysis import access
from .exposure import Impact, read_impact
from .ranking import Score, closed_units, rank
from .routing import Closures, View
from .scenarios import InvalidEdit, Saved, canonical, expand, fetch, store_snapshot

VERSION = (
    "custom-boundary-v1"
    if STUDY.startswith("custom-")
    else "canning-boundary-v1"
    if STUDY == "canning-v1"
    else "nagaon-boundary-v1"
)
ROUTE_VERSION = (
    "custom-route-boundary-v3"
    if STUDY.startswith("custom-")
    else "canning-route-boundary-v3"
    if STUDY == "canning-v1"
    else "nagaon-route-boundary-v3"
)
GRAPH_PATH = "prepared/" + STUDY + "/roads.graphml"
MASK_PATH = "new_water.tif"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Generate(Record):
    parent_id: str = Field(min_length=1, max_length=100)
    parent_digest: str = Field(min_length=64, max_length=64)
    graph_sha256: str
    radius_m: int = Field(ge=1, le=500, strict=True)
    seed: int = Field(ge=0, le=2147483647, strict=True)
    limit: int = Field(ge=1, le=20, strict=True)


class AccessPoint(Record):
    name: str
    distance_m: float | None
    connected_to_anchor: bool


class Simulation(Record):
    scenario_id: str
    scenario_digest: str
    selected: list[str]
    added_segments: list[str]
    reachable: int
    lost: list[str]
    isolated: list[str]
    access: dict[str, AccessPoint]
    reopenings: list[Score]


class Bundle(Record):
    created_at: str = Field(max_length=40)
    version: str
    warning: str
    study_version: str
    study_digest: str
    run_id: str
    detector: str
    evidence_sha256: str
    parameters: Generate
    routing_policy: str
    coverage_policy: str
    pre_existing: list[str]
    baseline: dict[str, AccessPoint]
    candidates: list[str]
    review_crossings: list[str]
    assets: dict[str, str]
    scenarios: list[Simulation]
    explanation: str | None
    checksum: str


class BatchInfo(Record):
    checksum: str
    created_at: str
    radius_m: int
    seed: int
    count: int


def edges(mask: Any, target: Grid) -> Any:
    """Only include shared edges between assessed water and assessed dry cells."""
    parts = []
    for a, b, dx, dy in [(mask[:, :-1], mask[:, 1:], 1, 0), (mask[:-1], mask[1:], 0, 1)]:
        y, x = np.nonzero(((a == 1) & (b == 0)) | ((a == 0) & (b == 1)))
        start = np.column_stack((x + dx, y + dy))
        parts.append(np.stack((start, start + [dy, dx]), axis=1))
    xy = np.concatenate(parts).astype("float64")
    xy[:, :, 0] = target.affine.c + xy[:, :, 0] * target.affine.a
    xy[:, :, 1] = target.affine.f + xy[:, :, 1] * target.affine.e
    return shapely.linestrings(xy)


def pool(
    case: Scenario, impact: Impact, target: Grid, mask: Any, radius: int
) -> tuple[dict[str, Any], list[str]]:
    boundary = edges(mask, target)
    if not len(boundary):
        return {}, []
    index = shapely.STRtree(boundary)
    project = Transformer.from_crs("EPSG:4326", target.crs, always_xy=True)
    existing = closed_units(case)
    roads = case.net.roads
    eligible = {}
    review = []
    for unit in sorted({canonical(case.net, k) for k in roads} - existing):
        members = expand(case.net, {unit})
        if any(
            impact.roads[k].state == "outside"
            or impact.roads[k].coverage + 1e-12 < impact.min_coverage
            for k in members
        ):
            continue
        lines = [
            shapely.LineString([project.transform(x, y) for x, y in roads[k].line]) for k in members
        ]
        geometry = lines[0] if len(lines) == 1 else shapely.MultiLineString(lines)
        if not len(index.query(geometry, predicate="dwithin", distance=radius)):
            continue
        if any(impact.roads[k].crossing for k in members):
            review.append(unit)
        else:
            eligible[unit] = geometry
    return eligible, review


def select(roads: dict[str, Any], plan: Generate) -> list[list[str]]:
    """Alternate singles and distinct pairs. Keep the search bounded even in dense areas."""
    ids = sorted(roads)
    if not ids:
        return []
    order = sorted(ids, key=lambda s: digest(f"{plan.seed}|{s}"))
    index = shapely.STRtree([roads[s] for s in ids])
    pairs: list[list[str]] = []
    for a in order:
        neighbours = index.query(roads[a], predicate="dwithin", distance=plan.radius_m)
        near = [ids[i] for i in neighbours if ids[i] != a and sorted([a, ids[i]]) not in pairs]
        if near:
            b = min(near, key=lambda s: digest(f"{plan.seed}|{a}|{s}"))
            pairs.append(sorted([a, b]))
        if len(pairs) >= plan.limit:
            break
    result = []
    for i, a in enumerate(order):
        result.append([a])
        if i < len(pairs):
            result.append(pairs[i])
        if len(result) >= plan.limit:
            break
    return result[: plan.limit]


def route_changes(parent: Scenario, eligible: dict[str, Any], plan: Generate) -> list[list[str]]:
    """Find distinct changes to current hospital distances near the water boundary."""
    snap = parent.snapshot
    targets = [h.node for h in snap.hospitals.values() if h.node]
    if not targets:
        return []
    nodes = [o.node for o in snap.origins.values() if o.node]
    view = View(parent.net, parent.closed)

    def nearest(node: str, blocked: Closures) -> Any:
        options = (view.route(node, target, blocked) for target in targets)
        return min((p for p in options if p), key=lambda p: p.score, default=None)

    routes = [nearest(n, Closures()) for n in nodes]
    used = {canonical(parent.net, a.segment) for p in routes if p for a in p.arcs}
    pool_ids = sorted(used & eligible.keys(), key=lambda u: digest(f"{plan.seed}|{u}"))
    # A closure outside the current shortest paths cannot change their distances.
    # Test singles first, then nearby pairs of those same candidates.
    singles = [[u] for u in pool_ids]
    pairs = [
        [a, b]
        for i, a in enumerate(pool_ids)
        for b in pool_ids[i + 1 :]
        if eligible[a].distance(eligible[b]) <= plan.radius_m
    ]
    seen = {tuple(p.score[1] if p else None for p in routes)}
    selected: list[list[str]] = []
    for chosen in singles + pairs[: max(50, plan.limit * 6)]:
        blocked = Closures(frozenset(expand(parent.net, set(chosen))))
        # Reuse the current path when it does not touch a removed road.
        after = [
            nearest(n, blocked) if p and p.units.segments & blocked.segments else p
            for n, p in zip(nodes, routes, strict=True)
        ]
        signature = tuple(p.score[1] if p else None for p in after)
        if signature in seen:
            continue
        seen.add(signature)
        selected.append(chosen)
        if len(selected) == plan.limit:
            break
    return selected


def connections(case: Scenario) -> dict[str, AccessPoint]:
    matrix = access(case).scenario
    if matrix is None:
        return {}
    return {
        row.origin: AccessPoint(
            name=case.snapshot.origins[row.origin].name,
            distance_m=min((v for v in row.current_m.values() if v is not None), default=None),
            connected_to_anchor=row.current_anchor,
        )
        for row in matrix.rows
    }


def simulate(
    parent: Scenario, batch: Bundle, chosen: list[str], i: int
) -> tuple[Simulation, Saved]:
    units = set(batch.pre_existing) | set(chosen)
    plan = batch.parameters
    key = digest(batch.version + batch.run_id + plan.model_dump_json() + str(i))
    saved = Saved(
        id="g-" + key[:32],
        label=f"Boundary · {batch.run_id[:6]} · {plan.radius_m} m · seed {plan.seed} · {i}",
        closed=expand(parent.net, units),
        closed_units=tuple(sorted(units)),
        run_id=None,
        radius_m=plan.radius_m,
        study_version=STUDY,
        graph_sha256=GRAPH,
        policy_version=POLICY,
        unknown_policy="include",
        parent_id=plan.parent_id,
        seed=plan.seed,
        action="generate",
        unit=None,
        requested_units=tuple(chosen),
        created_at=batch.created_at,
    )
    case = resolve(parent.snapshot, saved, POLICY)
    now = connections(case)
    before = batch.baseline
    recovery = rank(case, "recovery")
    result = Simulation(
        scenario_id=saved.id,
        scenario_digest=case.fingerprint,
        selected=chosen,
        added_segments=list(expand(parent.net, set(chosen))),
        reachable=recovery.reachable,
        lost=[
            k for k, v in now.items() if before[k].distance_m is not None and v.distance_m is None
        ],
        isolated=[
            k for k, v in now.items() if before[k].connected_to_anchor and not v.connected_to_anchor
        ],
        access=now,
        reopenings=recovery.ranked[:3],
    )
    return result, saved


def mismatch(message: str, field: str = "checksum") -> InvalidScene:
    return InvalidScene("version_mismatch", message, field, 409)


def signature(batch: Bundle) -> str:
    return digest(batch.model_dump_json(exclude={"checksum"}))


def compatible(local: Bundle, exported: Bundle) -> bool:
    if local.run_id == exported.run_id:
        return local == exported
    # A new run of identical inputs embeds the local job ID in the GeoTIFF tags.
    # Verify its own published file hash, then compare the pixels and configuration.
    if set(exported.assets) != {GRAPH_PATH, MASK_PATH} or exported.assets[GRAPH_PATH] != GRAPH:
        return False
    omit: dict[str, Any] = {
        "checksum": True,
        "created_at": True,
        "run_id": True,
        "assets": {MASK_PATH},
        "scenarios": {"__all__": {"scenario_id", "scenario_digest"}},
    }
    return local.model_dump(exclude=omit) == exported.model_dump(exclude=omit)


def build(
    db: Path, scene: str, plan: Generate, created: str, version: str = VERSION
) -> tuple[Bundle, list[Saved], Scenario]:
    if plan.graph_sha256 != GRAPH:
        raise mismatch("Graph digest mismatch. Reload the study.", "graph_sha256")
    snap, impact = read_impact(db, scene, 20)
    if version == ROUTE_VERSION:
        snap = planner_snapshot(snap)
        if impact.region != "full":
            scoped_origins = {k: o for k, o in snap.origins.items() if o.region == impact.region}
            snap = replace(snap, origins=scoped_origins)
    parent = fetch(db, snap, plan.parent_id)
    if parent.fingerprint != plan.parent_digest:
        raise mismatch("Starting scenario digest mismatch.", "parent_digest")
    if parent.preset.run_id:
        raise InvalidEdit("Choose a starting scenario without synthetic evidence.", "parent_id")
    report, folder = published(db, scene)
    with local_env(), rasterio.open(folder / MASK_PATH, driver="GTiff") as src:
        mask = src.read(1)
    identity = report.model_dump_json(
        include={
            "grid",
            "model_id",
            "threshold_db",
            "probability_threshold",
            "checkpoint_sha256",
            "preprocessing",
            "reference_sha256",
            "baseline_sha256",
        }
    )
    if report.region != "full":
        identity += report.region
    evidence = digest(
        identity
        + report.header.sha256
        + report.header.acquired.isoformat()
        + sha256(mask.tobytes()).hexdigest()
    )
    eligible, review = pool(parent, impact, report.grid, mask, plan.radius_m)
    assets = {
        GRAPH_PATH: GRAPH,
        MASK_PATH: next(a.sha256 for a in report.artifacts if a.name == MASK_PATH),
    }
    batch = Bundle(
        version=version,
        warning=WARNING,
        study_version=STUDY,
        study_digest=snap.fingerprint,
        run_id=scene,
        detector=report.model_id,
        evidence_sha256=evidence,
        parameters=plan,
        routing_policy=POLICY,
        coverage_policy=impact.policy,
        pre_existing=sorted(closed_units(parent)),
        baseline=connections(parent),
        candidates=sorted(eligible),
        review_crossings=review,
        assets=assets,
        scenarios=[],
        checksum="",
        created_at=created,
        explanation=None
        if eligible
        else "No open ordinary roads with at least 80% coverage near an assessed water boundary. Try a larger radius or another scene.",
    )
    snapshots = []
    choices = (
        route_changes(parent, eligible, plan)
        if version == ROUTE_VERSION
        else select(eligible, plan)
    )
    if version == ROUTE_VERSION and len(choices) < plan.limit and eligible:
        area = f" in {impact.region_label}" if impact.region != "full" else ""
        batch.explanation = (
            f"Found {len(choices)} distinct access changes{area} within {plan.radius_m} m. "
            "Try a wider radius, another starting scenario or a different radar scene."
        )
    for i, chosen in enumerate(choices, 1):
        result, saved = simulate(parent, batch, chosen, i)
        batch.scenarios.append(result)
        snapshots.append(saved)
    batch.checksum = signature(batch)
    return batch, snapshots, parent


def generate(
    db: Path, scene: str, plan: Generate, expected: Bundle | None = None, *, planner: bool = False
) -> Bundle:
    try:
        version = expected.version if expected else ROUTE_VERSION if planner else VERSION
        key = digest(version + scene + plan.model_dump_json())
        with connect(db) as conn:
            row = conn.execute(
                "SELECT payload FROM disruption_batches WHERE id=?", (key,)
            ).fetchone()
        stored = Bundle.model_validate_json(row["payload"]) if row else None
        created = (
            stored.created_at
            if stored
            else expected.created_at
            if expected
            else datetime.now(UTC).isoformat()
        )
        batch, snapshots, parent = build(db, scene, plan, created, version)
        if expected and not compatible(batch, expected):
            raise mismatch("Replay mismatch. Check the scene, graph, selected units and scores.")
        if stored:
            if batch != stored:
                raise mismatch("Saved batch differs from the current graph or evidence.")
            for result in batch.scenarios:
                if (
                    fetch(db, parent.snapshot, result.scenario_id).fingerprint
                    != result.scenario_digest
                ):
                    raise mismatch("Saved simulation digest mismatch.")
            return batch
        with connect(db, write=True) as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO disruption_batches(id,scene_id,parent_id,payload) VALUES(?,?,?,?)",
                (key, scene, plan.parent_id, batch.model_dump_json()),
            )
            if not cursor.rowcount:
                raise mismatch("This batch was saved concurrently. Load it from history.")
            for result, saved in zip(batch.scenarios, snapshots, strict=True):
                store_snapshot(conn, saved, parent.preset, result.scenario_digest)
        return batch
    except InvalidScene:
        raise
    except InvalidEdit as exc:
        raise InvalidScene("invalid_scenario", str(exc), exc.field) from exc
    except (OSError, KeyError, ValueError) as exc:
        raise mismatch(
            "Graph, evidence or snapshot mismatch. Check the local study and original run."
        ) from exc


def router(db: Path) -> APIRouter:
    api = APIRouter(prefix="/api/v1")

    @api.post("/scenes/{scene_id}/generate")
    def run(scene_id: str, plan: Generate, planner: bool = False) -> Bundle:
        return generate(db, scene_id, plan, planner=planner)

    @api.get("/scenes/{scene_id}/disruptions")
    def history(scene_id: str, parent_id: str, planner: bool = False) -> list[BatchInfo]:
        with connect(db) as conn:
            rows = conn.execute(
                "SELECT payload FROM disruption_batches WHERE scene_id=? AND parent_id=? ORDER BY rowid DESC",
                (scene_id, parent_id),
            ).fetchall()
        result = []
        for row in rows:
            batch = Bundle.model_validate_json(row["payload"])
            if planner and batch.version != ROUTE_VERSION:
                continue
            result.append(
                BatchInfo(
                    checksum=batch.checksum,
                    created_at=batch.created_at,
                    radius_m=batch.parameters.radius_m,
                    seed=batch.parameters.seed,
                    count=len(batch.scenarios),
                )
            )
        return result

    @api.get("/disruptions/{checksum}")
    def export(checksum: str) -> Bundle:
        with connect(db) as conn:
            row = conn.execute(
                "SELECT payload FROM disruption_batches WHERE json_extract(payload,'$.checksum')=?",
                (checksum,),
            ).fetchone()
        if not row:
            raise InvalidScene("unavailable", "No such disruption batch.", "checksum", 404)
        return replay(Bundle.model_validate_json(row["payload"]))

    @api.post("/disruptions/replay")
    def replay(bundle: Bundle, scene_id: str | None = None) -> Bundle:
        if bundle.parameters.graph_sha256 != GRAPH:
            raise mismatch("Graph digest mismatch.", "graph_sha256")
        if signature(bundle) != bundle.checksum or bundle.version not in (VERSION, ROUTE_VERSION):
            raise mismatch("Invalid bundle checksum or generator version.")
        return generate(db, scene_id or bundle.run_id, bundle.parameters, bundle)

    return api
