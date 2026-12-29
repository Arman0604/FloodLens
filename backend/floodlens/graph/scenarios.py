"""Immutable scenario history. Presets are read-only roots on the same graph."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from sqlite3 import Connection
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ..db import connect
from ..radar.profile import Region
from .adapter import (
    GRAPH,
    POLICY,
    PRESET_REGIONS,
    PRESETS,
    STUDY,
    Preset,
    Scenario,
    Snapshot,
    resolve,
)
from .routing import Network


class InvalidEdit(Exception):
    def __init__(self, message: str, field: str = "closed_units"):
        super().__init__(message)
        self.field = field


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    study_version: str
    graph_sha256: str | None = None
    parent_id: str | None = None
    parent_digest: str | None = None
    run_id: str | None = None
    unknown_policy: Literal["include"] = "include"
    seed: int | None = None
    label: str | None = Field(default=None, min_length=1, max_length=80)
    closed_units: list[str] | None = Field(default=None, max_length=15000)
    action: Literal["snapshot", "close", "reopen", "reset", "save"] = "snapshot"
    unit: str | None = None


class Saved(Preset, frozen=True):
    study_version: str
    graph_sha256: str
    policy_version: str
    unknown_policy: Literal["include"]
    parent_id: str | None
    seed: int | None
    closed_units: tuple[str, ...]
    action: str
    unit: str | None
    requested_units: tuple[str, ...]
    created_at: str


class Summary(BaseModel):
    id: str
    label: str
    closed: tuple[str, ...]
    closed_units: tuple[str, ...]
    parent_id: str | None
    created_at: str | None
    action: str
    unit: str | None
    run_id: str | None
    radius_m: int | None
    scenario_digest: str
    graph_sha256: str
    study_version: str
    policy_version: str
    unknown_policy: Literal["include"]
    seed: int | None
    requested_units: tuple[str, ...]
    region: Region | None = None


@lru_cache(maxsize=6)
def groups(net: Network) -> dict[str, tuple[str, ...]]:
    members: dict[str, list[str]] = defaultdict(list)
    for segment, arc in net.roads.items():
        if arc.group:
            members["group:" + arc.group].append(segment)
    return {k: tuple(sorted(v)) for k, v in members.items()}


def canonical(net: Network, unit: str) -> str:
    if unit in groups(net):
        return unit
    arc = net.roads.get(unit)
    if arc is None:
        raise InvalidEdit("Select a physical road or reviewed crossing in this study.")
    return "group:" + arc.group if arc.group else unit


def expand(net: Network, units: set[str]) -> tuple[str, ...]:
    return tuple(sorted({s for u in units for s in groups(net).get(u, (u,))}))


def summarize(p: Preset, fingerprint: str, net: Network) -> Summary:
    if isinstance(p, Saved):
        return Summary(**p.model_dump(), scenario_digest=fingerprint)
    units = tuple(sorted({canonical(net, u) for u in p.closed} | {"group:" + g for g in p.groups}))
    return Summary(
        id=p.id,
        label=p.label,
        closed=expand(net, set(units)),
        closed_units=units,
        parent_id=None,
        created_at=None,
        action="preset",
        unit=None,
        run_id=p.run_id,
        radius_m=p.radius_m,
        scenario_digest=fingerprint,
        graph_sha256=GRAPH,
        study_version=STUDY,
        policy_version=POLICY,
        unknown_policy="include",
        seed=None,
        requested_units=units,
        region=PRESET_REGIONS.get(p.id),
    )


def history(db: Path, snapshot: Snapshot) -> list[Summary]:
    net = snapshot.network
    items = []
    for p in PRESETS.values():
        try:
            fingerprint = resolve(snapshot, p, POLICY).fingerprint
            
        except ValueError as exc:
            if p.id == "fixture" and str(exc) == "Unknown evidence version":
                continue
            raise
        items.append(summarize(p, fingerprint, net))
    
    with connect(db) as conn:
        records = conn.execute(
            "SELECT snapshot,digest FROM scenarios WHERE study_id=? ORDER BY rowid DESC", (STUDY,)
        )
        items.extend(
            summarize(Saved.model_validate_json(r["snapshot"]), r["digest"], net) for r in records
        )
    return items


def fetch(db: Path, snapshot: Snapshot, id: str) -> Scenario:
    if id in PRESETS:
        return resolve(snapshot, PRESETS[id], POLICY)
    with connect(db) as conn:
        row = conn.execute(
            "SELECT snapshot,digest FROM scenarios WHERE id=? AND study_id=?", (id, STUDY)
        ).fetchone()
    if not row:
        raise InvalidEdit("Unknown scenario.", "scenario_id")
    saved = Saved.model_validate_json(row["snapshot"])
    case = resolve(snapshot, saved, POLICY)
    if (
        saved.id != id
        or saved.graph_sha256 != GRAPH
        or saved.study_version != STUDY
        or saved.policy_version != POLICY
        or case.fingerprint != row["digest"]
        or expand(case.net, set(saved.closed_units)) != saved.closed
    ):
        raise ValueError("Snapshot version mismatch")
    return case


def store_snapshot(conn: Connection, saved: Saved, parent: Preset, fingerprint: str) -> None:
    conn.execute(
        "INSERT INTO scenarios(id,study_id,saved_parent,snapshot,digest) VALUES(?,?,?,?,?)",
        (
            saved.id,
            STUDY,
            parent.id if isinstance(parent, Saved) else None,
            saved.model_dump_json(),
            fingerprint,
        ),
    )


def create(
    db: Path, snap: Snapshot, edit: Edit, *, impact: tuple[str, str, str] | None = None
) -> Summary:
    if edit.study_version != STUDY or edit.graph_sha256 not in (None, GRAPH):
        raise ValueError("Graph mismatch")
    parent = fetch(db, snap, edit.parent_id or "open")
    p = parent.preset
    if edit.parent_digest not in (None, parent.fingerprint) or (
        "run_id" in edit.model_fields_set and edit.run_id != p.run_id
    ):
        raise ValueError("Parent or run mismatch")
    net = parent.net
    previous = summarize(p, parent.fingerprint, net)
    units = set(previous.closed_units)
    action = edit.action
    if (action in ("close", "reopen")) != (edit.unit is not None):
        raise InvalidEdit("Specify one unit for a close or reopen action only.", "unit")
    if (action == "snapshot") != (edit.closed_units is not None):
        raise InvalidEdit("Supply closed_units only for a full snapshot.")
    if edit.unit is not None:
        unit = canonical(net, edit.unit)
        if (unit in units) == (action == "close"):
            raise InvalidEdit("This unit is already in that state.", "unit")
        units.symmetric_difference_update({unit})
    elif action == "reset":
        units.clear()
    elif edit.closed_units is not None:
        units = {canonical(net, u) for u in edit.closed_units}
    id = "s-" + uuid4().hex
    default_label = {
        "close": "Closed road",
        "reopen": "Reopened road",
        "save": "Saved copy",
        "reset": "Reset",
        "snapshot": "Snapshot",
    }[action]
    label = edit.label or f"{default_label} · {len(units)} closed · {id[2:8]}"
    saved = Saved(
        id=id,
        label=("Fixture · " if p.run_id else "") + label,
        closed=expand(net, units),
        closed_units=tuple(sorted(units)),
        run_id=p.run_id,
        radius_m=p.radius_m,
        study_version=STUDY,
        graph_sha256=GRAPH,
        policy_version=POLICY,
        unknown_policy=edit.unknown_policy,
        parent_id=edit.parent_id,
        seed=edit.seed if edit.seed is not None else previous.seed,
        action="impact" if impact else action,
        unit=edit.unit,
        requested_units=tuple(edit.closed_units or ()),
        created_at=datetime.now(UTC).isoformat(),
    )
    case = resolve(snap, saved, POLICY)
    with connect(db, write=True) as conn:
        store_snapshot(conn, saved, p, case.fingerprint)
        if impact is not None:
            conn.execute(
                "INSERT INTO impact_applications(scenario_id,measurement_id,preview_digest,payload) VALUES(?,?,?,?)",
                (id, *impact),
            )
    return summarize(saved, case.fingerprint, net)
