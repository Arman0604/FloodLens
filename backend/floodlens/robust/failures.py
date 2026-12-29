"""Reproduce one specific wrong pair by substituting road states into a reference."""

from collections.abc import Callable
from typing import Any

from ..graph.routing import Closures, Network, View
from .metrics import States


def reduce_errors(
    errors: list[str], predicate: Callable[[set[str]], bool], budget: int
) -> dict[str, Any]:
    current = sorted(set(errors))
    calls = 0

    class Exhausted(Exception):
        pass

    def check(ids: list[str]) -> bool:
        nonlocal calls
        if calls >= budget:
            raise Exhausted
        calls += 1
        return predicate(set(ids))

    complete = False
    try:
        if not check(current):
            raise ValueError("Full witness failed. Check graph and closure policy.")
        chunks = 2
        while len(current) > 2:
            size = (len(current) + chunks - 1) // chunks
            if size == 1:
                break
            for i in range(0, len(current), size):
                trial = current[:i] + current[i + size :]
                if check(trial):
                    current = trial
                    chunks = max(2, chunks - 1)
                    break
            else:
                chunks *= 2
        while current:
            for i in range(len(current)):
                trial = current[:i] + current[i + 1 :]
                if check(trial):
                    current = trial
                    break
            else:
                break
        complete = True
    except Exhausted:
        pass
    return dict(
        original=sorted(errors), reduced=current, complete=complete, checks=calls, budget=budget
    )


def access_states(
    net: Network, roads: States, pairs: dict[str, tuple[str, str]]
) -> tuple[States, list[str]]:
    """Include then exclude all unresolved roads. A disagreement means unknown access."""
    closed = {k for k, v in roads.items() if v is True}
    unknown = {k for k, v in roads.items() if v is None}
    open_view = View(net, Closures(frozenset(closed)))
    strict = View(net, Closures(frozenset(closed | unknown))) if unknown else open_view
    result: States = {}
    boundary: list[str] = []
    # With no boundary segments, only reachability matters. A single reverse
    # traversal per hospital answers every origin without changing unknowns.
    if pairs and not any(a.boundary for a in net.arcs):
        for target in {end for _, end in pairs.values()}:
            possible = open_view.reverse([target])
            definite = strict.reverse([target]) if unknown else possible
            for key, (origin, end) in pairs.items():
                if end == target:
                    result[key] = (
                        False if origin not in possible else True if origin in definite else None
                    )
        return result, boundary
    for key, (start, end) in pairs.items():
        optimistic = open_view.route(start, end)
        certain = strict.route(start, end) if optimistic and unknown else optimistic
        if (
            optimistic
            and any(a.boundary for a in optimistic.arcs)
            or certain
            and any(a.boundary for a in certain.arcs)
        ):
            boundary.append(key)
        result[key] = False if optimistic is None else True if certain else None
    return result, boundary


def replay(net: Network, case: dict[str, Any], ids: list[str]) -> bool:
    source: States = {s: True for s in case["closed"]}
    source.update({s: None for s in case["unknown"]})
    source.update({s: case["changes"][s] for s in ids})
    pair = case["pair"]
    output, _ = access_states(net, source, {pair: (case["start"], case["end"])})
    return bool(output[pair] is case["observed"])


def witness(
    net: Network,
    ref: States,
    pred: States,
    key: str,
    nodes: tuple[str, str],
    expected: bool,
    observed: bool,
    budget: int = 96,
    synthetic: bool = False,
) -> dict[str, Any]:
    if expected == observed:
        raise ValueError("No access discrepancy")
    changes = {s: pred[s] for s in sorted(ref) if ref[s] != pred[s]}
    case = dict(
        pair=key,
        start=nodes[0],
        end=nodes[1],
        expected=expected,
        observed=observed,
        synthetic=synthetic,
        closed=sorted(s for s, v in ref.items() if v is True),
        unknown=sorted(s for s, v in ref.items() if v is None),
        changes=changes,
    )
    if access_states(net, ref, {key: nodes})[0][key] is not expected:
        raise ValueError("Reference outcome changed. Check graph and closure policy.")
    case.update(reduce_errors(list(changes), lambda ids: replay(net, case, sorted(ids)), budget))
    return case
