"""Versioned comparisons and policy-matched hospital access matrices."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import numpy as np
import rasterio
from pydantic import BaseModel

from ..prepare import checksum
from ..radar.api import published
from ..radar.profile import InvalidScene, local_env
from .adapter import Scenario
from .exposure import DEFAULT_EXPOSURE, Lengths, analyse, read_impact
from .routing import (
    Alternatives,
    Closures,
    Evidence,
    Network,
    Objective,
    PathResult,
    Point,
    RouteFilters,
    View,
)

BAND_M = 25


class Version(BaseModel):
    study_version: str
    graph_sha256: str
    scenario_digest: str
    policy_version: str
    run_id: str | None
    evidence_source: Literal["synthetic", "none", "radar"]
    model: str | None
    evidence_date: str | None
    imagery_date: str | None
    snapshot: str
    band_radius_m: int | None
    band_complete: bool
    assessed_segments: int
    total_segments: int


def version(case: Scenario) -> Version:
    geo = case.snapshot.study.geography
    assert geo
    fixture = case.preset.run_id is not None
    return Version(
        study_version=case.snapshot.study.id,
        graph_sha256=geo.graph_sha256,
        scenario_digest=case.fingerprint,
        policy_version=case.policy,
        run_id=case.scene or case.preset.run_id,
        evidence_source="radar" if case.scene else "synthetic" if fixture else "none",
        model=case.detector,
        evidence_date=case.acquired,
        imagery_date=case.acquired or (None if fixture else geo.radar_date),
        snapshot=geo.snapshot,
        band_radius_m=BAND_M if case.scene and case.net.band_ready else case.preset.radius_m,
        band_complete=case.net.band_ready and bool(case.scene or case.preset.radius_m),
        assessed_segments=sum(s in ("clear", "flagged") for s in case.net.states.values()),
        total_segments=len(case.net.roads),
    )


@lru_cache(maxsize=3)
def water_screen(db: Path, scene: str, base: Network) -> dict[str, Lengths]:
    """Screen the actual road geometry, including water that is not a new flood."""
    report, folder = published(db, scene)
    target = report.grid

    def read(name: str) -> Any:
        path = folder / name
        item = next((a for a in report.artifacts if a.name == name), None)
        if not item or not path.is_file() or checksum(path) != item.sha256:
            raise InvalidScene("version_mismatch", f"Missing or changed {name}.", "scene_id", 409)
        with local_env(), rasterio.open(path, driver="GTiff") as src:
            if (
                src.crs.to_string() != target.crs
                or src.transform != target.affine
                or src.shape != (target.height, target.width)
                or src.nodata != 255
                or src.count != 1
            ):
                raise ValueError("Incompatible water raster")
            return src.read(1)

    water = read("water.tif")
    reference = read("reference.tif")
    if (
        not np.isin(water, [0, 1, 255]).all()
        or (water == 1).sum() != report.water_cells
        or (water != 255).sum() != report.radar_cells
        or not np.isin(reference, [0, 1, 2, 3, 4, 5, 255]).all()
    ):
        raise ValueError("Inconsistent water masks")
    # A mapped bridge or tunnel may span prior water. A positive radar detection
    # on the structure itself still rules it out. Preserve nodata outside the scene.
    surface = np.where((water == 0) & np.isin(reference, [3, 5]), 1, water)
    return analyse(base, target, surface, [], 0, structure_mask=water).roads


@lru_cache(maxsize=3)
def radar_network(db: Path, scene: str, base: Network, proximity: bool) -> Network:
    snapshot, impact = read_impact(db, scene, DEFAULT_EXPOSURE)
    if snapshot.network.roads.keys() != base.roads.keys():
        raise ValueError("Scene graph mismatch")
    near: dict[str, int] = {}
    if proximity:
        report, folder = published(db, scene)
        with local_env(), rasterio.open(folder / "new_water.tif", driver="GTiff") as src:
            water = src.read(1) == 1
        # Expand by grid-cell centre distance. Padding prevents wraparound.
        step = report.grid.resolution_m
        radius = int(BAND_M // step)
        padded = np.pad(water, radius)
        height, width = water.shape
        band = water.copy()
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                if (dx**2 + dy**2) * step**2 <= BAND_M**2:
                    y, x = radius + dy, radius + dx
                    band |= padded[y : y + height, x : x + width]
        lengths = analyse(base, report.grid, band.astype("uint8"), [], 0)
        near = {
            k: round(base.roads[k].mm * r.exposed_m / r.total_m) for k, r in lengths.roads.items()
        }
    screen = water_screen(db, scene, base)
    evidence = {
        k: Evidence(
            near_mm=near.get(k),
            water_hazard=screen[k].exposed_m > 0,
            # Count the union of detected and prior water once, including small overlaps.
            water_mm=max(1, round(screen[k].exposed_m * 1000)) if screen[k].exposed_m > 0 else 0,
            radar_complete=screen[k].assessed_m + 1e-8 >= screen[k].total_m,
            coverage=Decimal(str(row.coverage)),
            total_coverage=Decimal(str(min(1.0, row.assessed_m / row.total_m))),
            overlap=Decimal(str(row.exposed_m)),
            flagged=row.state in ("flagged", "review"),
            review=base.roads[k].review,
        )
        for k, row in impact.roads.items()
    }
    net = Network(base.nodes, base.arcs, evidence)
    # Match Impact's coverage and exposure thresholds, including partial overlaps.
    net.states = {
        k: "clear" if r.state == "unflagged" else "unknown" if r.state == "outside" else r.state
        for k, r in impact.roads.items()
    }
    return net


@lru_cache(maxsize=12)
def with_radar(db: Path, scene: str, case: Scenario, proximity: bool) -> Scenario:
    report, _ = published(db, scene)
    return replace(
        case,
        net=radar_network(db, scene, case.net, proximity),
        scene=scene,
        acquired=report.header.acquired.isoformat(),
        detector=report.model_id,
    )


class Line(BaseModel):
    type: Literal["LineString"] = "LineString"
    coordinates: list[Point]


class Route(BaseModel):
    status: str
    distance_m: float | None = None
    near_m: float | None = None
    exposed_m: float | None = None
    unassessed_m: float | None = None
    water_m: float | None = None
    water_segments: list[str] = []
    bridges: int = 0
    untagged_water: int = 0
    added_vs_current_m: float | None = None
    added_vs_baseline_m: float | None = None
    segment_ids: list[str] = []
    directed_ids: list[str] = []
    bridge_groups: list[str] = []
    geometry: Line | None = None
    evidence: dict[str, int] = {}
    warnings: list[str] = []


class Shared(BaseModel):
    pair: tuple[str, str]
    policy: str
    segments: list[str]
    bridge_groups: list[str]
    crossing_segments: list[str]
    disconnecting_segments: list[str]
    disconnecting_groups: list[str]


class Comparison(BaseModel):
    version: Version
    origin: str
    hospital: str
    objective: Objective
    backup_requested: bool
    baseline: Route
    current: Route
    flood_aware: Route
    backup: Route
    detour: Route
    least_exposed: Route
    detour_for: str
    shared: list[Shared]
    excluded: dict[str, int]
    warnings: list[str]


def describe(
    net: Network,
    path: PathResult | None,
    reason: str,
    baseline: PathResult | None = None,
    current: PathResult | None = None,
) -> Route:
    if path is None:
        return Route(status=reason)
    coords: list[Point] = []
    for a in path.arcs:
        if len(a.line) < 2 or (coords and coords[-1] != a.line[0]):
            raise ValueError("Geometry gap")
        coords.extend(a.line[1:] if coords else a.line)
    length = path.score[1]
    states: Counter[str] = Counter(net.states[a.segment] for a in path.arcs)
    untagged = sum(1 for a in path.arcs if a.water_crossing)
    bridge_count = sum(1 for a in path.arcs if a.review == "bridge")
    warnings = [s for s in ("flagged", "unknown", "review") if states[s]]
    if untagged:
        warnings.append("water_crossing")
    if any(a.boundary for a in path.arcs):
        warnings.append("boundary")
    has_radar = bool(net.evidence) and all(a.segment in net.evidence for a in path.arcs)
    exposed_m = (
        round(sum(float(net.evidence[a.segment].overlap) for a in path.arcs), 1)
        if has_radar
        else None
    )
    screened = has_radar and all(
        net.evidence[a.segment].radar_complete and net.evidence[a.segment].water_mm is not None
        for a in path.arcs
    )
    unassessed_total = 0.0
    if has_radar:
        for a in path.arcs:
            ev = net.evidence[a.segment]
            cov = ev.total_coverage if ev.total_coverage is not None else ev.coverage
            unassessed_total += a.mm * (1 - float(cov)) / 1000
    unassessed_m = round(unassessed_total, 1) if has_radar else None
    return Route(
        status="FOUND",
        distance_m=length / 1000,
        near_m=sum(net.evidence[a.segment].near_mm or 0 for a in path.arcs) / 1000
        if net.band_ready
        else None,
        exposed_m=exposed_m,
        unassessed_m=unassessed_m,
        water_m=sum(net.evidence[a.segment].water_mm or 0 for a in path.arcs) / 1000
        if screened
        else None,
        water_segments=[a.segment for a in path.arcs if net.evidence[a.segment].water_hazard]
        if screened
        else [],
        bridges=bridge_count,
        untagged_water=untagged,
        added_vs_current_m=(length - current.score[1]) / 1000 if current else None,
        added_vs_baseline_m=(length - baseline.score[1]) / 1000 if baseline else None,
        segment_ids=[a.segment for a in path.arcs],
        directed_ids=[a.key for a in path.arcs],
        bridge_groups=sorted(path.units.groups),
        geometry=Line(coordinates=coords) if coords else None,
        evidence=dict(states),
        warnings=warnings,
    )


def compare_units(
    search: Alternatives, a: PathResult, b: PathResult, left: str, right: str, policy: str
) -> Shared:
    shared, critical = search.shared(a, b)
    return Shared(
        pair=(left, right),
        policy=policy,
        segments=sorted(shared.segments),
        bridge_groups=sorted(shared.groups),
        crossing_segments=sorted(
            {arc.segment for arc in a.arcs + b.arcs if arc.group in shared.groups}
        ),
        disconnecting_segments=sorted(critical.segments),
        disconnecting_groups=sorted(critical.groups),
    )


@lru_cache(maxsize=64)
def compare(
    case: Scenario,
    origin: str,
    hospital: str,
    objective: Objective,
    backup: bool,
    filters: RouteFilters = RouteFilters(),
) -> Comparison:
    snapshot = case.snapshot
    places = snapshot.origins | snapshot.hospitals
    u, v = places[origin], places[hospital]
    net = case.net
    meta = version(case)
    warnings = ["UNVERIFIED_ENTRANCE"] if {origin, hospital} & snapshot.hospitals.keys() else []
    strict = View(
        net,
        case.closed,
        True,
        objective if meta.band_complete else "distance",
        radar=bool(case.scene),
        filters=filters,
    )
    start, end = u.node, v.node
    if not start or not end:
        empty = Route(status="OUTSIDE_COVERAGE")
        return Comparison(
            version=meta,
            origin=origin,
            hospital=hospital,
            objective=objective,
            backup_requested=backup,
            baseline=empty,
            current=empty,
            flood_aware=empty,
            backup=empty,
            detour=empty,
            least_exposed=empty,
            detour_for="current",
            shared=[],
            excluded=dict(strict.excluded),
            warnings=warnings + [u.exclusion or v.exclusion or "INVALID_SNAP"],
        )
    baseline = View(net, filters=filters).route(start, end)
    scenario = View(net, case.closed, filters=filters)
    current = scenario.route(start, end) if case.closed != Closures() else baseline
    gap = "SCENARIO_DISCONNECTED" if baseline else "BASELINE_DISCONNECTED"
    if not current and filters != RouteFilters():
        # Relax one constraint at a time for the explanation only.
        allow_levels = replace(filters, avoid_self_crossings=False)
        if filters.avoid_self_crossings and View(net, case.closed, filters=allow_levels).route(
            start, end
        ):
            gap = "SELF_CROSSING_REQUIRED"
        elif filters.avoid_radar_water and View(
            net, case.closed, filters=RouteFilters(avoid_mapped_water=True)
        ).route(start, end):
            gap = "RADAR_WATER_BLOCKED"
        elif View(net, case.closed).route(start, end):
            gap = "MAPPED_WATER_BLOCKED"
        elif View(net).route(start, end):
            gap = "SCENARIO_DISCONNECTED"
    primary = None
    if not meta.run_id:
        reason = "EVIDENCE_REQUIRED"
    elif objective == "proximity" and not meta.band_complete:
        reason = "PROXIMITY_UNAVAILABLE"
    elif not current:
        reason = gap
    else:
        reason = "NO_QUALIFYING_ROUTE"
        primary = strict.route(start, end)
    independent = None
    backup_reason = "NOT_REQUESTED" if not backup else reason
    if backup and primary:
        backup_reason = "NO_INDEPENDENT_BACKUP" if primary.arcs else "SAME_NODE"
        independent = strict.independent(start, end, primary)
    shared = []
    detour = None
    reference = primary or current
    label = "flood_aware" if primary else "current"
    if reference and reference.arcs:
        search = Alternatives(strict if primary else scenario, start, end)
        if case.scene:
            if primary:
                risk = View(
                    net, case.closed, strict=True, radar=True, minimize_risk=True, filters=filters
                )
                detour = risk.route(start, end)
        else:
            detour = search.detour(reference)
        if detour:
            shared.append(
                compare_units(
                    search, reference, detour, label, "detour", "strict" if primary else "scenario"
                )
            )
        if primary and current:
            shared.append(
                compare_units(
                    Alternatives(scenario, start, end),
                    current,
                    primary,
                    "current",
                    "flood_aware",
                    "scenario",
                )
            )
    # Preserve the strict dry result and its failure reason. This second analysis
    # is only available on fully scanned roads when water exclusion is off.
    least_exposed = None
    if (
        case.scene
        and current
        and current.arcs
        and not detour
        and filters.avoid_mapped_water
        and not filters.avoid_radar_water
    ):
        exposure = View(net, case.closed, radar=True, minimize_exposure=True, filters=filters)
        least_exposed = exposure.route(start, end)
    return Comparison(
        version=meta,
        origin=origin,
        hospital=hospital,
        objective=objective,
        backup_requested=backup,
        baseline=describe(net, baseline, gap),
        current=describe(net, current, gap, baseline),
        flood_aware=describe(net, primary, reason, baseline, current),
        backup=describe(net, independent, backup_reason, baseline, current),
        detour=describe(
            net,
            detour,
            ("SAME_NODE" if start == end else "NO_DRY_ROUTE" if case.scene else "NO_DETOUR")
            if reference
            else gap,
            baseline,
            current,
        ),
        least_exposed=describe(net, least_exposed, "UNAVAILABLE", baseline, current),
        detour_for=label,
        shared=shared,
        excluded=dict(strict.excluded),
        warnings=warnings,
    )


class AccessRow(BaseModel):
    origin: str
    baseline_m: dict[str, float | None]
    current_m: dict[str, float | None]
    baseline_unreachable: bool
    lost_last: bool
    baseline_anchor: bool
    current_anchor: bool
    newly_isolated: bool


class Matrix(BaseModel):
    rows: list[AccessRow]
    lost_last: int
    newly_isolated: int
    baseline_unreachable: int


class Connectivity(BaseModel):
    destination: str
    reachable_pairs: int
    total_pairs: int
    avoid_radar_water: bool
    prefer_no_self_crossings: bool


class Access(BaseModel):
    connectivity: Connectivity | None = None
    version: Version
    scenario: Matrix | None
    strict: Matrix | None
    excluded: dict[str, str]
    status: str
    strict_status: str


def matrix(
    net: Network,
    closed: Closures,
    origins: dict[str, str],
    hospitals: dict[str, str],
    anchor: str,
    strict: bool,
) -> Matrix:
    before, after = View(net, strict=strict), View(net, closed, strict)

    def distances(view: View) -> dict[str, dict[str, float | None]]:
        values = {h: view.reverse([target]) for h, target in hospitals.items()}
        return {
            o: {h: costs[n] / 1000 if n in costs else None for h, costs in values.items()}
            for o, n in origins.items()
        }

    baseline, current = distances(before), distances(after)
    had, has = before.reverse(hospitals.values()), after.reverse(hospitals.values())
    old, now = before.reverse([anchor]), after.reverse([anchor])
    rows = [
        AccessRow(
            origin=o,
            baseline_m=baseline[o],
            current_m=current[o],
            baseline_unreachable=n not in had,
            lost_last=n in had and n not in has,
            baseline_anchor=n in old,
            current_anchor=n in now,
            newly_isolated=n in old and n not in now,
        )
        for o, n in origins.items()
    ]
    return Matrix(
        rows=rows,
        lost_last=sum(r.lost_last for r in rows),
        newly_isolated=sum(r.newly_isolated for r in rows),
        baseline_unreachable=sum(r.baseline_unreachable for r in rows),
    )


@lru_cache(maxsize=12)
def access(case: Scenario) -> Access:
    snap = case.snapshot
    excluded = {
        e.id: e.exclusion for e in [*snap.origins.values(), *snap.hospitals.values()] if e.exclusion
    }
    origins = {i: e.node for i, e in snap.origins.items() if e.node}
    hospitals = {i: e.node for i, e in snap.hospitals.items() if e.node}

    def get(strict: bool) -> Matrix | None:
        if not hospitals or not origins:
            return None
        return matrix(case.net, case.closed, origins, hospitals, snap.study.anchor, strict)

    status = "OK" if hospitals and origins else "OUTSIDE_COVERAGE"
    return Access(
        version=version(case),
        scenario=get(False),
        strict=get(True) if case.preset.run_id else None,
        excluded=excluded,
        status=status,
        strict_status=status if case.preset.run_id else "EVIDENCE_REQUIRED",
    )


def planner_places(case: Scenario) -> dict[str, str]:
    places = case.snapshot.origins | case.snapshot.hospitals
    return {key: place.node for key, place in places.items() if place.node}


@lru_cache(maxsize=36)
def destination_paths(
    net: Network,
    origins: tuple[tuple[str, str], ...],
    target: str,
    closed: Closures,
    filters: RouteFilters,
) -> dict[str, PathResult | None]:
    # Match the map's preference for simple paths, retaining the same closure
    # and water rules where a grade-separated crossing is the only connection.
    preferred = View(net, closed, filters=filters)
    allowed = (
        View(net, closed, filters=replace(filters, avoid_self_crossings=False))
        if filters.avoid_self_crossings
        else preferred
    )
    paths = {}
    for key, node in origins:
        path = preferred.route(node, target)
        if not path and allowed is not preferred:
            path = allowed.route(node, target)
        paths[key] = path
    return paths


@lru_cache(maxsize=20)
def network_connections(
    net: Network, nodes: tuple[str, ...], closed: Closures, filters: RouteFilters
) -> int:
    # Each ordered pair counts once. Direction matters on one-way roads.
    view = View(net, closed, filters=filters)
    count = 0
    for index, target in enumerate(nodes):
        reached = view.reverse([target])
        count += sum(i != index and node in reached for i, node in enumerate(nodes))
    return count


@lru_cache(maxsize=24)
def planner_access(case: Scenario, destination: str, filters: RouteFilters) -> Access:
    places = planner_places(case)
    target = places[destination]
    origins = tuple((key, node) for key, node in places.items() if key != destination)
    before = destination_paths(case.net, origins, target, Closures(), filters)
    after = destination_paths(case.net, origins, target, case.closed, filters)
    connectivity_filters = replace(filters, avoid_self_crossings=False)
    anchor = case.snapshot.study.anchor
    old = View(case.net, filters=connectivity_filters).reverse([anchor])
    now = View(case.net, case.closed, filters=connectivity_filters).reverse([anchor])
    rows = []
    for key, node in origins:
        prior, current = before[key], after[key]
        rows.append(
            AccessRow(
                origin=key,
                baseline_m={destination: prior.score[1] / 1000 if prior else None},
                current_m={destination: current.score[1] / 1000 if current else None},
                baseline_unreachable=prior is None,
                lost_last=prior is not None and current is None,
                baseline_anchor=node in old,
                current_anchor=node in now,
                newly_isolated=node in old and node not in now,
            )
        )
    return Access(
        version=version(case),
        connectivity=Connectivity(
            destination=destination,
            reachable_pairs=network_connections(
                case.net, tuple(places.values()), case.closed, connectivity_filters
            ),
            total_pairs=len(places) * len(origins),
            avoid_radar_water=filters.avoid_radar_water,
            prefer_no_self_crossings=filters.avoid_self_crossings,
        ),
        scenario=Matrix(
            rows=rows,
            lost_last=sum(r.lost_last for r in rows),
            newly_isolated=sum(r.newly_isolated for r in rows),
            baseline_unreachable=sum(r.baseline_unreachable for r in rows),
        ),
        strict=None,
        excluded={},
        status="OK",
        strict_status="NOT_REQUESTED",
    )
