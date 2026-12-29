"""All distances and search costs are integer millimetres."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from heapq import heappop, heappush
from typing import Literal

from shapely import STRtree
from shapely.geometry import LineString

Point = tuple[float, float]
Objective = Literal["distance", "proximity"]
State = Literal["unknown", "flagged", "review", "clear"]


@dataclass(frozen=True)
class Arc:
    start: str
    end: str
    key: str
    segment: str
    mm: int
    line: tuple[Point, ...] = ()
    group: str | None = None
    review: str | None = None
    boundary: bool = False
    water_crossing: bool = False


@dataclass(frozen=True)
class Evidence:
    coverage: Decimal
    overlap: Decimal
    flagged: bool = False
    review: str | None = None
    near_mm: int | None = None
    valid: bool = True
    total_coverage: Decimal | None = None
    water_hazard: bool = False
    radar_complete: bool = True
    water_mm: int | None = None

    def state(self) -> State:
        if (
            not self.valid
            or not self.overlap.is_finite()
            or not self.coverage.is_finite()
            or self.overlap < 0
            or not 0 <= self.coverage <= 1
        ):
            return "unknown"
        if self.flagged or self.overlap > 0:
            return "flagged"
        if self.review:
            return "review"
        return "clear" if self.coverage == 1 else "unknown"


@dataclass(frozen=True)
class Closures:
    segments: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()

    def blocks(self, arc: Arc) -> bool:
        return arc.segment in self.segments or arc.group in self.groups


@dataclass(frozen=True)
class PathResult:
    arcs: tuple[Arc, ...]
    score: tuple[int, int]

    @property
    def units(self) -> Closures:
        return Closures(
            frozenset(a.segment for a in self.arcs),
            frozenset(a.group for a in self.arcs if a.group),
        )


class Network:
    def __init__(
        self,
        nodes: Iterable[str],
        arcs: Iterable[Arc],
        evidence: Mapping[str, Evidence] | None = None,
    ):
        self.nodes = frozenset(nodes)
        self.arcs = tuple(sorted(arcs, key=lambda a: a.key))
        self.roads: dict[str, Arc] = {}
        self.groups: set[str] = set()
        self.evidence = dict(evidence or {})
        self.states: dict[str, State] = {}
        keys = set()
        for a in self.arcs:
            if (
                type(a.mm) is not int
                or a.mm <= 0
                or a.start not in self.nodes
                or a.end not in self.nodes
                or not a.segment
                or a.key in keys
            ):
                raise ValueError("Invalid arc or length")
            keys.add(a.key)
            old = self.roads.setdefault(a.segment, a)
            if (old.mm, old.group, old.review, {old.start, old.end}) != (
                a.mm,
                a.group,
                a.review,
                {a.start, a.end},
            ):
                raise ValueError("Inconsistent physical segment")
            if a.group:
                self.groups.add(a.group)
            row = self.evidence.get(a.segment)
            state: State = row.state() if row else "unknown"
            if a.review and state != "flagged":
                state = "review"
            self.states[a.segment] = state
        if self.evidence.keys() - self.roads.keys():
            raise ValueError("Stale evidence segment")
        self.band_ready = bool(self.roads) and all(
            r in self.evidence
            and type(self.evidence[r].near_mm) is int
            and 0 <= (self.evidence[r].near_mm or 0) <= a.mm
            for r, a in self.roads.items()
        )

    @cached_property
    def crossing_pairs(self) -> dict[str, set[str]]:
        """Pairs of roads that intersect in plan view away from a shared junction."""
        roads = [a for a in self.roads.values() if len(a.line) >= 2]
        if not roads:
            return {}
        lines = [LineString(a.line) for a in roads]
        index = STRtree(lines)
        conflicts: dict[str, set[str]] = defaultdict(set)
        for i, j in zip(*index.query(lines, predicate="intersects")):
            if i >= j:
                continue
            a, b = roads[i], roads[j]
            if {a.start, a.end} & {b.start, b.end}:
                # Prepared roads are individual pairs of consecutive OSM nodes.
                if len(a.line) == len(b.line) == 2 or not lines[i].crosses(lines[j]):
                    continue
            conflicts[a.segment].add(b.segment)
            conflicts[b.segment].add(a.segment)
        return dict(conflicts)

    def validate(self, closed: Closures) -> None:
        if closed.segments - self.roads.keys() or closed.groups - self.groups:
            raise ValueError("Stale closure unit")


@dataclass(frozen=True)
class RouteFilters:
    avoid_self_crossings: bool = False
    avoid_mapped_water: bool = False
    avoid_radar_water: bool = False


class View:
    def __init__(
        self,
        net: Network,
        closed: Closures = Closures(),
        strict: bool = False,
        objective: Objective = "distance",
        radar: bool = False,
        minimize_risk: bool = False,
        filters: RouteFilters = RouteFilters(),
        minimize_exposure: bool = False,
    ):
        net.validate(closed)
        self.net = net
        self.conflicts = net.crossing_pairs if filters.avoid_self_crossings else {}
        self.band = objective == "proximity"
        if minimize_exposure and (not radar or strict or minimize_risk or self.band):
            raise ValueError("Exposure comparison requires its own radar objective")
        self.minimize_risk = minimize_risk or minimize_exposure
        self.risk: dict[str, int] = {}
        if minimize_risk and not radar:
            raise ValueError("Safest routing requires radar")
        if self.band and (not strict or not net.band_ready):
            raise ValueError("PROXIMITY_UNAVAILABLE")
        self.excluded: Counter[str] = Counter()
        self.out: dict[str, list[Arc]] = defaultdict(list)
        self.inc: dict[str, list[Arc]] = defaultdict(list)
        blocked = set()
        for segment, a in net.roads.items():
            reason: str = (
                "closed" if closed.blocks(a) else net.states[segment] if strict else "clear"
            )
            if reason == "closed":
                blocked.add(segment)
                self.excluded[reason] += 1
                continue
            row = net.evidence.get(segment)
            if a.water_crossing and (
                filters.avoid_mapped_water
                or filters.avoid_radar_water
                or minimize_risk
                or minimize_exposure
                or (radar and strict)
            ):
                reason = "water_crossing"
            elif (
                (filters.avoid_radar_water or minimize_risk)
                and row
                and (row.water_hazard or row.flagged or row.overlap != 0)
            ):
                reason = "water_detected"
            elif minimize_exposure:
                # For comparison only. Never treat an unobserved stretch as dry.
                if not row or not row.valid or not row.radar_complete or row.water_mm is None:
                    reason = "missing_radar"
                elif row.water_mm < 0 or (row.water_hazard and not row.water_mm):
                    raise ValueError("Invalid water measurement")
                else:
                    self.risk[segment] = row.water_mm
            elif minimize_risk:
                if not row or not row.valid or not row.radar_complete:
                    reason = "missing_radar"
                else:
                    # Radar can be dry even when the historical reference is missing.
                    cov = row.total_coverage if row.total_coverage is not None else row.coverage
                    self.risk[segment] = (
                        a.mm if a.review and cov < 1 else round(a.mm * (1 - float(cov)))
                    )
                    reason = "clear"
            elif radar and reason in ("unknown", "review") and not net.evidence[segment].flagged:
                continue
            if reason != "clear":
                blocked.add(segment)
                self.excluded[reason] += 1
        for a in net.arcs:
            if a.segment not in blocked:
                self.out[a.start].append(a)
                self.inc[a.end].append(a)

    def route(self, start: str, end: str, remove: Closures = Closures()) -> PathResult | None:
        self.net.validate(remove)
        if start not in self.net.nodes or end not in self.net.nodes:
            raise ValueError("Unknown endpoint")
        first = self._shortest(start, end, remove)
        if first is None or not self.conflicts:
            return first
        # Any route avoiding a geometric crossing must omit at least one of
        # its two links. Search both possibilities in increasing cost order.
        # Never join disconnected roads at their visual intersection.
        queue = [(first.score, 0, remove, first)]
        seen = {remove}
        while queue:
            _, _, banned, candidate = heappop(queue)
            visited: set[str] = set()
            for arc in candidate.arcs:
                other = self.conflicts.get(arc.segment)
                if other and not visited.isdisjoint(other):
                    pair = (arc.segment, min(visited.intersection(other)))
                    break
                visited.add(arc.segment)
            else:
                return candidate
            for key in pair:
                extra = Closures(banned.segments | {key}, banned.groups)
                if extra in seen:
                    continue
                seen.add(extra)
                alternative = self._shortest(start, end, extra)
                if alternative:
                    heappush(queue, (alternative.score, len(seen), extra, alternative))
        return None

    def _shortest(self, start: str, end: str, remove: Closures) -> PathResult | None:
        previous: dict[str, Arc] = {}
        best = {start: (0, 0)}
        heap = [(0, 0, start)]
        while heap:
            near, length, node = heappop(heap)
            if best[node] != (near, length):
                continue
            if node == end:
                path = []
                while node != start:
                    arc = previous[node]
                    path.append(arc)
                    node = arc.start
                return PathResult(tuple(reversed(path)), (near, length))
            for a in self.out.get(node, ()):
                if remove.blocks(a):
                    continue
                extra = (self.net.evidence[a.segment].near_mm or 0) if self.band else 0
                if self.minimize_risk:
                    extra = self.risk[a.segment]
                score = (near + extra, length + a.mm)
                if a.end not in best or score < best[a.end]:
                    best[a.end] = score
                    previous[a.end] = a
                    heappush(heap, (*score, a.end))
        return None

    def reverse(self, targets: Iterable[str]) -> dict[str, int]:
        """Distances to any target, respecting the original arc directions."""
        best = {t: 0 for t in targets}
        heap: list[tuple[int, str]] = []
        for t in best:
            heappush(heap, (0, t))
        while heap:
            length, node = heappop(heap)
            if best[node] != length:
                continue
            for a in self.inc.get(node, ()):
                cost = length + a.mm
                if a.start not in best or cost < best[a.start]:
                    best[a.start] = cost
                    heappush(heap, (cost, a.start))
        return best

    def independent(self, start: str, end: str, primary: PathResult) -> PathResult | None:
        if not primary.arcs:
            return None
        other = self.route(start, end, primary.units)
        if other:
            assert primary.units.segments.isdisjoint(other.units.segments)
            assert primary.units.groups.isdisjoint(other.units.groups)
        return other


class Alternatives:
    """Single-unit failures are evaluated independently on the same view."""

    def __init__(self, view: View, start: str, end: str):
        self.view = view
        self.start = start
        self.end = end
        self.results: dict[Closures, PathResult | None] = {}

    def without(self, unit: Closures) -> PathResult | None:
        if unit not in self.results:
            self.results[unit] = self.view.route(self.start, self.end, unit)
        return self.results[unit]

    def detour(self, primary: PathResult) -> PathResult | None:
        choices = (self.without(Closures(frozenset([s]))) for s in sorted(primary.units.segments))
        return min((p for p in choices if p), key=lambda p: p.score, default=None)

    def shared(self, primary: PathResult, other: PathResult) -> tuple[Closures, Closures]:
        a, b = primary.units, other.units
        common = Closures(a.segments & b.segments, a.groups & b.groups)
        if not common.segments and not common.groups:
            return common, common
        # Test the loss of each common unit independently in a single reachability pass.
        # Bit i reaches a node iff a path exists there with unit i removed. A path
        # using a crossing link cannot later take its conflicting counterpart.
        segments = {key: 1 << i for i, key in enumerate(sorted(common.segments))}
        groups = {key: 1 << (len(segments) + i) for i, key in enumerate(sorted(common.groups))}
        unresolved = (1 << (len(segments) + len(groups))) - 1
        # First identify unavoidable cuts ignoring level conflicts. They remain
        # cuts under stricter rules, so never enumerate crossing combinations
        # to try to find an impossible bypass for these bits.
        cuts = 0
        if self.view.conflicts:
            reached = {self.start: unresolved}
            pending = deque([self.start])
            while pending:
                node = pending.popleft()
                for arc in self.view.out.get(node, ()):
                    passed = reached[node] & ~segments.get(arc.segment, 0)
                    if arc.group:
                        passed &= ~groups.get(arc.group, 0)
                    old = reached.get(arc.end, 0)
                    if passed & ~old:
                        reached[arc.end] = old | passed
                        pending.append(arc.end)
            cuts = unresolved & ~reached.get(self.end, 0)
            unresolved &= ~cuts

        empty: frozenset[str] = frozenset()
        seen: dict[tuple[str, frozenset[str]], int] = {}
        queue = deque([(self.start, empty, unresolved)])
        while queue and unresolved:
            # A dense set of flyovers can give rise to exponentially many
            # blocked sets. Finish remaining tests by exact filtered routing.
            if len(seen) > 2 * len(self.view.net.nodes):
                for unit, bit in segments.items():
                    if unresolved & bit and self.without(Closures(frozenset([unit]))):
                        unresolved &= ~bit
                for group, bit in groups.items():
                    if unresolved & bit and self.without(Closures(groups=frozenset([group]))):
                        unresolved &= ~bit
                break
            node, blocked, tests = queue.popleft()
            tests &= unresolved & ~seen.get((node, blocked), 0)
            if blocked:
                tests &= ~seen.get((node, empty), 0)
            if not tests:
                continue
            if node == self.end:
                unresolved &= ~tests
                continue
            seen[node, blocked] = seen.get((node, blocked), 0) | tests
            for arc in self.view.out.get(node, ()):
                if arc.segment in blocked:
                    continue
                passed = tests & ~segments.get(arc.segment, 0)
                if arc.group:
                    passed &= ~groups.get(arc.group, 0)
                conflicts = self.view.conflicts.get(arc.segment)
                exclude = blocked | conflicts if conflicts else blocked
                passed &= ~seen.get((arc.end, exclude), 0)
                if passed:
                    queue.append((arc.end, exclude, passed))
        unresolved |= cuts
        return common, Closures(
            frozenset(key for key, bit in segments.items() if unresolved & bit),
            frozenset(key for key, bit in groups.items() if unresolved & bit),
        )
