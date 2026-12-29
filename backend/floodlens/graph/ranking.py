"""Exact one-at-a-time hospital reachability changes on a fixed closure snapshot."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from ..db import connect, digest
from ..models import Job
from .adapter import GRAPH, PLACES, STUDY, Scenario, load
from .analysis import destination_paths, planner_places
from .routing import Network, RouteFilters, View
from .scenarios import canonical, fetch

Mode = Literal["criticality", "recovery"]


class RankRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode


class Score(BaseModel):
    unit: str
    gain: int
    origins: list[str]


class Ranking(BaseModel):
    mode: Mode
    destination: str | None = None
    study_version: str
    graph_sha256: str
    scenario_digest: str
    policy: Literal["scenario-include-v1", "planner-destination-v1"] = "scenario-include-v1"
    unit_of_benefit: Literal["neighbourhoods", "origins"] = "neighbourhoods"
    eligible: int
    reachable: int
    ranked: list[Score]


@lru_cache(maxsize=8)
def units_for(net: Network) -> frozenset[str]:
    return frozenset(canonical(net, s) for s in net.roads)


def candidates(net: Network, closed: frozenset[str], mode: Mode) -> frozenset[str]:
    available = units_for(net)
    if not closed <= available:
        raise ValueError("Unknown closure unit")
    return closed if mode == "recovery" else available - closed


def score(
    net: Network,
    closed: frozenset[str],
    mode: Mode,
    origins: dict[str, str],
    hospitals: set[str],
    allowed_segments: set[str] | None = None,
    candidate_units: Iterable[str] | None = None,
) -> tuple[int, list[Score]]:
    """Each bit represents a separate experiment. The extra bit is unchanged access."""
    all_candidates = candidates(net, closed, mode)
    ids = sorted(all_candidates & set(candidate_units) if candidate_units is not None else all_candidates)
    index = {u: i for i, u in enumerate(ids)}
    baseline = 1 << len(ids)
    all_bits = (baseline << 1) - 1
    # Reverse multi-source reachability. An edge propagates only the experiments
    # in which it is open. A reviewed crossing uses one bit across all its arcs.
    incoming: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for arc in net.arcs:
        if allowed_segments is not None and arc.segment not in allowed_segments:
            continue
        unit = canonical(net, arc.segment)
        bit = 1 << index[unit] if unit in index else 0
        allowed = bit if unit in closed else all_bits ^ bit
        if allowed:
            incoming[arc.end].append((arc.start, allowed))
    reach = {h: all_bits for h in hospitals}
    queue = deque(hospitals)
    queued = set(hospitals)
    while queue:
        node = queue.popleft()
        queued.remove(node)
        mask = reach[node]
        for other, allowed in incoming.get(node, ()):
            old = reach.get(other, 0)
            if old == all_bits:
                continue
            updated = old | (mask & allowed)
            if old != updated:
                reach[other] = updated
                if other not in queued:
                    queue.append(other)
                    queued.add(other)
    affected: dict[int, list[str]] = defaultdict(list)
    reachable = 0
    for name, node in sorted(origins.items()):
        bits = reach.get(node, 0)
        had = bool(bits & baseline)
        reachable += had
        changed = (all_bits ^ bits) if had else bits
        while changed:
            lowest = changed & -changed
            affected[lowest.bit_length() - 1].append(name)
            changed ^= lowest
    rows = [
        Score(unit=unit, gain=len(affected[i]), origins=affected[i]) for i, unit in enumerate(ids)
    ]
    rows.sort(key=lambda r: (-r.gain, r.unit))
    return reachable, rows


def closed_units(case: Scenario) -> frozenset[str]:
    return frozenset(canonical(case.net, u) for u in case.closed.segments) | frozenset(
        "group:" + g for g in case.closed.groups
    )


@lru_cache(maxsize=8)
def rank(case: Scenario, mode: Mode) -> Ranking:
    snap = case.snapshot
    origins = {i: e.node for i, e in snap.origins.items() if e.node}
    hospitals = {e.node for e in snap.hospitals.values() if e.node}
    if not origins or not hospitals:
        raise ValueError("No eligible endpoints")
    reachable, rows = score(case.net, closed_units(case), mode, origins, hospitals)
    if mode == "criticality" and tuple(origins) == PLACES:
        # Break ties by the number of current shortest hospital paths using the unit.
        uses: Counter[str] = Counter()
        view = View(case.net, case.closed)
        for node in origins.values():
            for target in hospitals:
                route = view.route(node, target)
                if route:
                    uses.update({canonical(case.net, arc.segment) for arc in route.arcs})
        rows.sort(key=lambda r: (-r.gain, -uses[r.unit], r.unit))
    return Ranking(
        mode=mode,
        study_version=STUDY,
        graph_sha256=GRAPH,
        scenario_digest=case.fingerprint,
        eligible=len(origins),
        reachable=reachable,
        ranked=rows,
    )


def _network_criticality(
    case: Scenario,
    closed: frozenset[str],
    destination: str,
    roads: set[str],
    filters: RouteFilters,
) -> list[Score]:
    """Rank critical open roads across top connected places when destination has 0 routes."""
    all_places = planner_places(case)
    hospitals = set(case.snapshot.hospitals)
    view = View(case.net, case.closed, filters=filters)
    hubs: list[tuple[int, int, str, str]] = []
    for other_dest, other_target in all_places.items():
        if other_dest == destination:
            continue
        rev = view.reverse([other_target])
        cnt = sum(1 for k, n in all_places.items() if k != other_dest and n in rev)
        if cnt:
            hubs.append((cnt, 0 if other_dest in hospitals else 1, other_dest, other_target))
    hubs.sort(key=lambda item: (-item[0], item[1], item[2]))
    trip_losses: Counter[str] = Counter()
    affected: dict[str, set[str]] = defaultdict(set)
    uses: Counter[str] = Counter()
    for _, _, other_dest, other_target in hubs[:2]:
        other_origins = {k: v for k, v in all_places.items() if k != other_dest}
        paths = destination_paths(
            case.net, tuple(other_origins.items()), other_target, case.closed, filters
        )
        active_units: set[str] = set()
        for path in paths.values():
            if path:
                path_units = {canonical(case.net, arc.segment) for arc in path.arcs}
                uses.update(path_units)
                active_units.update(path_units)
        _, d_rows = score(
            case.net, closed, "criticality", other_origins, {other_target}, roads, active_units
        )
        for row in d_rows:
            if row.gain:
                trip_losses[row.unit] += row.gain
                affected[row.unit].update(row.origins)
    units = [u for u in (trip_losses.keys() | uses.keys()) if trip_losses[u] or uses[u]]
    units.sort(key=lambda u: (-trip_losses[u], -len(affected[u]), -uses[u], u))
    return [
        Score(unit=u, gain=len(affected[u]), origins=sorted(affected[u])) for u in units[:5]
    ]


@lru_cache(maxsize=24)
def planner_rank(case: Scenario, mode: Mode, destination: str, filters: RouteFilters) -> Ranking:
    places = planner_places(case)
    target = places.pop(destination)
    # Apply immutable water exclusions first. Each simulation then changes
    # exactly one closure, even for a multi-segment bridge group.
    permitted = View(case.net, filters=filters)
    roads = {arc.segment for arcs in permitted.out.values() for arc in arcs}
    closed = closed_units(case)
    paths = destination_paths(case.net, tuple(places.items()), target, case.closed, filters)
    uses: Counter[str] = Counter()
    active_units: set[str] | None = None
    if mode == "criticality":
        active_units = set()
        for path in paths.values():
            if path:
                path_units = {canonical(case.net, arc.segment) for arc in path.arcs}
                uses.update(path_units)
                active_units.update(path_units)
    reachable, rows = score(case.net, closed, mode, places, {target}, roads, active_units)
    if reachable != sum(p is not None for p in paths.values()):
        raise ValueError("Destination reachability mismatch")
    if mode == "criticality":
        rows = [r for r in rows if r.gain or uses[r.unit]]
        rows.sort(key=lambda r: (-r.gain, -uses[r.unit], r.unit))
        rows = rows[:5]
        if not rows:
            rows = _network_criticality(case, closed, destination, roads, filters)
    return Ranking(
        mode=mode,
        destination=destination,
        study_version=STUDY,
        graph_sha256=GRAPH,
        scenario_digest=case.fingerprint,
        policy="planner-destination-v1",
        unit_of_benefit="origins",
        eligible=len(places),
        reachable=reachable,
        ranked=rows,
    )


def enqueue_rank(path: Path, case: Scenario, mode: Mode) -> Job:
    key = digest(f"scenario-include-v1:{GRAPH}:{case.fingerprint}:{mode}")
    with connect(path, write=True) as conn:
        # A failed attempt stays in the audit trail under its original digest.
        while row := conn.execute("SELECT * FROM jobs WHERE input_digest=?", (key,)).fetchone():
            if row["state"] != "failed":
                return Job(**row)
            key = digest(f"{key}:retry:{row['id']}")
        uid = uuid4().hex
        conn.execute(
            "INSERT INTO jobs(id,study_id,kind,input_digest) VALUES(?,?,?,?)",
            (uid, STUDY, mode, key),
        )
        conn.execute(
            "INSERT INTO ranking_inputs(job_id,scenario_id,scenario_digest,mode) VALUES(?,?,?,?)",
            (uid, case.preset.id, case.fingerprint, mode),
        )
        return Job(**conn.execute("SELECT * FROM jobs WHERE id=?", (uid,)).fetchone())


def execute_rank(path: Path, job: Job) -> Ranking:
    with connect(path) as conn:
        row = conn.execute("SELECT * FROM ranking_inputs WHERE job_id=?", (job.id,)).fetchone()
    case = fetch(path, load(path, GRAPH), row["scenario_id"])
    if case.fingerprint != row["scenario_digest"] or row["mode"] != job.kind:
        raise ValueError("Ranking version mismatch")
    return rank(case, row["mode"])


def output(path: Path, case: Scenario, job_id: str) -> Ranking | None:
    with connect(path) as conn:
        row = conn.execute(
            """SELECT result FROM outputs o JOIN ranking_inputs i ON i.job_id=o.job_id
            WHERE o.job_id=? AND i.scenario_digest=? AND i.scenario_id=?""",
            (job_id, case.fingerprint, case.preset.id),
        ).fetchone()
    return Ranking.model_validate_json(row["result"]) if row else None
