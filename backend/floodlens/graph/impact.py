"""Preview changes against an immutable parent. Only apply writes a scenario."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from ..db import connect, digest
from ..radar.profile import InvalidScene, Region, region_inside
from .adapter import GRAPH, STUDY, Scenario, Snapshot, planner_snapshot
from .exposure import DEFAULT_EXPOSURE, Impact, read_impact
from .routing import Closures, View
from .scenarios import Edit, InvalidEdit, Summary, canonical, create, expand, fetch


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    measurement_id: str
    exposure_pct: Literal[20, 40]
    parent_id: str
    parent_digest: str
    omit: list[str] = Field(default_factory=list, max_length=15000)
    reviewed: list[str] = Field(default_factory=list, max_length=15000)


class ApplyDecision(Decision):
    preview_digest: str


class Reach(BaseModel):
    origin: str
    hospital: str
    before_m: float | None
    include_m: float | None
    exclude_m: float | None
    uncertain: bool


class NetworkAccess(BaseModel):
    reachable_before: int
    longer: int
    disconnected: int


class Proposal(BaseModel):
    scene_id: str
    policy: str
    decision: Decision
    additions: list[str]
    inherited: int
    access: list[Reach]
    preview_digest: str
    network: NetworkAccess | None = None


def access_rows(
    case: Scenario, additions: set[str], uncertain: set[str], *, region: Region = "full"
) -> tuple[list[Reach], NetworkAccess]:
    snap = case.snapshot
    chosen = set(case.closed.segments) | additions
    views = [
        View(case.net, case.closed),
        View(case.net, Closures(frozenset(chosen))),
        View(case.net, Closures(frozenset(chosen | uncertain))),
    ]
    # Count unique starting nodes with a route to the nearest hospital, excluding
    # the hospital itself. Use the same directed graph as the place preview.
    targets = {h.node for h in snap.hospitals.values() if h.node}
    before, after = (view.reverse(targets) for view in views[:2])
    starts = before.keys() - targets
    geo = snap.study.geography
    if region != "full" and geo and snap.node_coords:
        coords = snap.node_coords
        starts = {
            n
            for n in starts
            if n in coords and bool(region_inside(coords[n][0], coords[n][1], geo.bounds, region))
        }
    network = NetworkAccess(
        reachable_before=len(starts),
        longer=sum(after[n] > before[n] for n in starts if n in after),
        disconnected=len(starts - after.keys()),
    )
    rows = []
    for hospital in snap.hospitals.values():
        if not hospital.node:
            continue
        costs = (
            [before, after, views[2].reverse(targets)]
            if len(targets) == 1
            else [v.reverse([hospital.node]) for v in views]
        )
        for origin in snap.origins.values():
            if not origin.node or (region != "full" and origin.region != region):
                continue
            prior_m, inc, exc = [c[origin.node] / 1000 if origin.node in c else None for c in costs]
            rows.append(
                Reach(
                    origin=origin.name,
                    hospital=hospital.name,
                    before_m=prior_m,
                    include_m=inc,
                    exclude_m=exc,
                    uncertain=(inc is None) != (exc is None),
                )
            )
    return rows, network


def propose(case: Scenario, data: Impact, plan: Decision) -> Proposal:
    if (
        case.fingerprint != plan.parent_digest
        or case.preset.id != plan.parent_id
        or data.measurement_id != plan.measurement_id
        or data.exposure_pct != plan.exposure_pct
    ):
        raise ValueError("Preview changed")
    if case.preset.run_id:
        raise InvalidEdit("Use a scenario without synthetic flood evidence.", "parent_id")
    available = {
        s for s, row in data.roads.items() if row.state == "flagged"
    } - case.closed.segments
    review = {s for s, row in data.roads.items() if row.state == "review"}
    unknown = {s for s, row in data.roads.items() if row.state == "unknown"}
    if set(plan.omit) - available or set(plan.reviewed) - (review - case.closed.segments):
        raise InvalidEdit("Only omit candidates or explicitly add exposed crossings.", "reviewed")
    requested = (available - set(plan.omit)) | set(plan.reviewed)
    additions = list(expand(case.net, {canonical(case.net, s) for s in requested}))
    rows, network = access_rows(case, set(additions), unknown | review, region=data.region)
    value = Proposal(
        scene_id=data.scene_id,
        policy=data.policy,
        decision=plan,
        additions=additions,
        inherited=len(case.closed.segments),
        access=rows,
        network=network,
        preview_digest="",
    )
    value.preview_digest = digest(value.model_dump_json())
    return value


def router(db: Path) -> APIRouter:
    api = APIRouter(prefix="/api/v1")

    def evidence(scene: str, pct: int) -> tuple[Snapshot, Impact]:
        if pct not in (20, 40):
            raise InvalidScene("invalid_policy", "Select 20% or 40% exposure.", "exposure_pct")
        try:
            return read_impact(db, scene, pct)
        except InvalidScene:
            raise
        except (OSError, ValueError, KeyError) as exc:
            raise InvalidScene(
                "version_mismatch", "Reload the graph and scene.", "scene_id", 409
            ) from exc

    def review(scene: str, plan: Decision) -> tuple[Snapshot, Proposal]:
        snap, data = evidence(scene, plan.exposure_pct)
        try:
            parent = fetch(db, planner_snapshot(snap), plan.parent_id)
            return snap, propose(parent, data, plan)
        except InvalidEdit as exc:
            raise InvalidScene("invalid_decision", str(exc), exc.field) from exc
        except (ValueError, KeyError) as exc:
            raise InvalidScene(
                "version_mismatch", "Preview has changed. Reload the scene.", "parent_id", 409
            ) from exc

    @api.get("/scenes/{scene_id}/impact")
    def impact(
        scene_id: str,
        response: Response,
        exposure_pct: int = Query(DEFAULT_EXPOSURE),
    ) -> Impact:
        cache_control = (
            "private, max-age=3600" if STUDY.startswith("custom-") else "public, max-age=3600"
        )
        response.headers["Cache-Control"] = cache_control
        return evidence(scene_id, exposure_pct)[1]

    @api.post("/scenes/{scene_id}/impact/preview")
    def preview(scene_id: str, plan: Decision) -> Proposal:
        return review(scene_id, plan)[1]

    @api.post("/scenes/{scene_id}/impact/apply", status_code=201)
    def apply(scene_id: str, request: ApplyDecision) -> Summary:
        plan = Decision.model_validate(request.model_dump(exclude={"preview_digest"}))
        snap, result = review(scene_id, plan)
        if request.preview_digest != result.preview_digest:
            raise InvalidScene(
                "stale_preview", "Preview the selected changes again.", "preview_digest", 409
            )
        if not result.additions:
            raise InvalidScene("empty_preview", "No additional closures are selected.", "omit")
        parent = fetch(db, planner_snapshot(snap), plan.parent_id)
        edit = Edit(
            study_version=STUDY,
            graph_sha256=GRAPH,
            parent_id=plan.parent_id,
            parent_digest=plan.parent_digest,
            closed_units=sorted(set(parent.closed.segments) | set(result.additions)),
            label=f"Radar simulation · {scene_id[:6]} · {plan.exposure_pct}% · +{len(result.additions)}",
        )
        return create(
            db,
            snap,
            edit,
            impact=(plan.measurement_id, result.preview_digest, result.model_dump_json()),
        )

    @api.get("/scenarios/{scenario_id}/impact")
    def audit(scenario_id: str) -> Proposal:
        with connect(db) as conn:
            row = conn.execute(
                "SELECT payload,preview_digest FROM impact_applications WHERE scenario_id=?",
                (scenario_id,),
            ).fetchone()
        if not row:
            raise InvalidScene(
                "unavailable", "No radar application for this snapshot.", "scenario_id", 404
            )
        record = Proposal.model_validate_json(row["payload"])
        original = record.model_copy(update={"preview_digest": ""})
        if (
            # Older records predate the network summary. Verify the fields saved at the time.
            digest(original.model_dump_json(exclude_unset=True)) != record.preview_digest
            or record.preview_digest != row["preview_digest"]
        ):
            raise InvalidScene(
                "version_mismatch", "The application record has changed.", "scenario_id", 409
            )
        return record

    return api
