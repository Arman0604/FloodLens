"""Planner constraints are applied to the graph before geometry is drawn."""

from decimal import Decimal

from shapely.geometry import LineString

from floodlens.graph.routing import (
    Alternatives,
    Arc,
    Closures,
    Evidence,
    Network,
    RouteFilters,
    View,
)


def test_self_crossing_uses_shortest_real_detour_in_both_branches():
    points = {"a": (-1, -1), "b": (1, 1), "c": (-1, 1), "d": (1, -1), "e": (-2, 2), "f": (-2, -2)}
    links = {"ab": 3, "bc": 2, "cd": 3, "ae": 4, "eb": 4, "cf": 3, "fd": 4}
    net = Network(
        points,
        [Arc(k[0], k[1], k, k, cost, (points[k[0]], points[k[1]])) for k, cost in links.items()],
    )
    assert View(net).route("a", "d").score == (0, 8)
    view = View(net, filters=RouteFilters(avoid_self_crossings=True))
    path = view.route("a", "d")
    assert [a.key for a in path.arcs] == ["ab", "bc", "cf", "fd"]
    assert path.score == (0, 12)
    assert LineString([points["a"]] + [a.line[-1] for a in path.arcs]).is_simple
    other = view.route("a", "d", Closures(frozenset(["cf"])))
    assert [a.key for a in other.arcs] == ["ae", "eb", "bc", "cd"]
    assert view.route("a", "d", Closures(frozenset(["cf", "ae"]))) is None
    assert view.route("d", "a") is None
    shared, critical = Alternatives(view, "a", "d").shared(path, path)
    assert shared.segments == path.units.segments
    assert critical.segments == {"bc"}


def test_shortest_avoids_untagged_water_even_when_radar_is_disabled():
    arcs = [
        Arc("a", "b", "direct", "direct", 1, water_crossing=True),
        Arc("a", "x", "ramp", "ramp", 2),
        Arc("x", "b", "span", "span", 3, review="bridge"),
        Arc("a", "b", "dry", "dry", 7),
    ]
    evidence = {a.key: Evidence(Decimal(1), Decimal(0), water_hazard=a.key == "span") for a in arcs}
    net = Network("abx", arcs, evidence)
    assert View(net).route("a", "b").score == (0, 1)
    mapped = RouteFilters(avoid_mapped_water=True)
    assert View(net, filters=mapped).route("a", "b").score == (0, 5)
    radar = RouteFilters(avoid_mapped_water=True, avoid_radar_water=True)
    assert View(net, filters=radar).route("a", "b").score == (0, 7)
    assert View(net, filters=radar).route("a", "b", Closures(frozenset(["dry"]))) is None


def test_lowest_exposure_is_a_separate_fully_scanned_comparison():
    roads = [
        Arc("a", "b", "direct", "direct", 10000),
        Arc("a", "c", "first", "first", 11000),
        Arc("c", "b", "last", "last", 2000),
        Arc("a", "b", "gap", "gap", 1000),
        Arc("a", "b", "river", "river", 1000, water_crossing=True),
    ]
    mm = {"direct": 5000, "first": 1000, "last": 0, "gap": 0, "river": 0}
    net = Network(
        "abc",
        roads,
        {
            k: Evidence(
                Decimal(1), Decimal(0), water_hazard=v > 0, radar_complete=k != "gap", water_mm=v
            )
            for k, v in mm.items()
        },
    )
    assert View(net, strict=True, radar=True, minimize_risk=True).route("a", "b") is None
    view = View(net, radar=True, minimize_exposure=True)
    best = view.route("a", "b")
    assert best.score == (1000, 13000)
    assert [a.segment for a in best.arcs] == ["first", "last"]
    assert view.route("a", "b", Closures(frozenset(["last"]))).score == (5000, 10000)
    assert view.route("b", "a") is None
    strict = View(
        net, radar=True, minimize_exposure=True, filters=RouteFilters(avoid_radar_water=True)
    )
    assert strict.route("a", "b") is None
