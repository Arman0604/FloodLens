import os
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ..layers import error
from ..models import Job, Problem
from .adapter import GRAPH, POLICY, STUDY, Endpoint, Scenario, load, planner_snapshot
from .analysis import (
    Access,
    Comparison,
    access,
    compare,
    matrix,
    planner_access,
    planner_places,
    version,
    with_radar,
)
from .ranking import (
    Ranking,
    RankRequest,
    candidates,
    closed_units,
    enqueue_rank,
    output,
    planner_rank,
    rank,
)
from .routing import Closures, Objective, RouteFilters
from .scenarios import (
    Edit,
    InvalidEdit,
    Summary,
    canonical,
    create,
    expand,
    fetch,
    groups,
    history,
    summarize,
)


class AccessPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    closed_units: list[str] = Field(default_factory=list, max_length=15000)


class Catalog(BaseModel):
    study_version: str
    graph_sha256: str
    origins: list[Endpoint]
    hospitals: list[Endpoint]
    scenarios: list[Summary]
    group_members: dict[str, tuple[str, ...]]


def endpoints(path: Path) -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/scenarios", responses={409: {"model": Problem}, 422: {"model": Problem}}
    )

    @router.get("", response_model=Catalog)
    def catalog(study_id: str, graph_sha256: str | None = None) -> Catalog | JSONResponse:
        if study_id != STUDY:
            return error(409, "version_mismatch", "No route presets for this study.", "study_id")
        try:
            snapshot = planner_snapshot(load(path, graph_sha256))
            items = history(path, snapshot)
        except (OSError, KeyError, ValueError):
            return error(
                409, "version_mismatch", "Check the prepared study and graph.", "graph_sha256"
            )
        return Catalog(
            study_version=STUDY,
            graph_sha256=GRAPH,
            origins=list(snapshot.origins.values()),
            hospitals=list(snapshot.hospitals.values()),
            scenarios=items,
            group_members=groups(snapshot.network),
        )

    def select(
        scenario_id: str,
        graph_sha256: str | None = None,
        study_version: str = STUDY,
        policy_version: str = POLICY,
        scenario_digest: str | None = None,
        run_id: str | None = None,
        planner: bool = False,
    ) -> Scenario | JSONResponse:
        try:
            snapshot = load(path, graph_sha256)
            case = fetch(path, planner_snapshot(snapshot) if planner else snapshot, scenario_id)
            if (
                study_version != STUDY
                or policy_version != POLICY
                or scenario_digest not in (None, case.fingerprint)
                or run_id not in (None, case.preset.run_id)
            ):
                raise ValueError("Stale request")
            return case
        except InvalidEdit as exc:
            return error(422, "invalid_input", str(exc), exc.field)
        except (OSError, KeyError, ValueError):
            return error(
                409,
                "version_mismatch",
                "Reload the current graph, run and scenario.",
                "scenario_id",
            )

    @router.post("", response_model=Summary, status_code=201)
    def save(edit: Edit) -> Summary | JSONResponse:
        try:
            return create(path, load(path, edit.graph_sha256), edit)
        except InvalidEdit as exc:
            return error(422, "invalid_input", str(exc), exc.field)
        except (OSError, KeyError, ValueError):
            return error(
                409, "version_mismatch", "Check the parent, graph and run versions.", "parent_id"
            )

    @router.get("/{scenario_id}", response_model=Summary)
    def replay(case: Scenario | JSONResponse = Depends(select)) -> Summary | JSONResponse:
        if isinstance(case, JSONResponse):
            return case
        return summarize(case.preset, case.fingerprint, case.net)

    def impact_context(
        case: Scenario | JSONResponse = Depends(select),
        planner: bool = False,
        destination: str | None = None,
        scene_id: str | None = None,
        avoid_self_crossings: bool = False,
        avoid_radar_water: bool = False,
    ) -> tuple[Scenario, str | None, RouteFilters] | JSONResponse:
        if isinstance(case, JSONResponse):
            return case
        if destination is None:
            return case, None, RouteFilters()
        if not planner or destination not in planner_places(case):
            return error(
                422, "invalid_input", "Select a mapped planner destination.", "destination"
            )
        if avoid_radar_water:
            if not scene_id or case.preset.run_id:
                return error(422, "invalid_input", "Select a radar scene.", "scene_id")
            try:
                case = with_radar(path, scene_id, case, False)
            except (ValueError, OSError, KeyError):
                return error(409, "version_mismatch", "Reload the radar scene.", "scene_id")
        return (
            case,
            destination,
            RouteFilters(
                avoid_self_crossings=avoid_self_crossings,
                avoid_mapped_water=True,
                avoid_radar_water=avoid_radar_water,
            ),
        )

    @router.post("/{scenario_id}/rank", response_model=Ranking, responses={202: {"model": Job}})
    def ranking(
        request: RankRequest,
        planner: bool = False,
        context: tuple[Scenario, str | None, RouteFilters] | JSONResponse = Depends(impact_context),
    ) -> Ranking | JSONResponse:
        if isinstance(context, JSONResponse):
            return context
        case, destination, filters = context
        if destination is not None:
            return planner_rank(case, request.mode, destination, filters)
        if planner:
            result = rank(case, request.mode)
            if request.mode == "criticality":
                return result.model_copy(update={"ranked": result.ranked[:5]})
            return result
        if len(candidates(case.net, closed_units(case), request.mode)) > 128:
            if os.environ.get("FLOODLENS_INLINE_WORKER") == "1":
                return rank(case, request.mode)
            job = enqueue_rank(path, case, request.mode)
            return JSONResponse(job.model_dump(mode="json"), status_code=202)
        return rank(case, request.mode)

    @router.get(
        "/{scenario_id}/rank/{job_id}", response_model=Ranking, responses={404: {"model": Problem}}
    )
    def read_rank(
        job_id: str, case: Scenario | JSONResponse = Depends(select)
    ) -> Ranking | JSONResponse:
        if isinstance(case, JSONResponse):
            return case
        return output(path, case, job_id) or error(
            404, "missing_result", "No published ranking for this scenario.", "job_id"
        )

    @router.get("/{scenario_id}/routes", response_model=Comparison)
    def routes(
        origin: Annotated[str, Query(min_length=1)],
        destination: Annotated[str | None, Query(min_length=1)] = None,
        hospital: Annotated[str | None, Query(min_length=1)] = None,
        scene_id: str | None = None,
        case: Scenario | JSONResponse = Depends(select),
        objective: Objective = "distance",
        backup: bool = False,
        planner: bool = False,
        avoid_self_crossings: bool = False,
        avoid_radar_water: bool = False,
    ) -> Comparison | JSONResponse:
        if isinstance(case, JSONResponse):
            return case
        target = destination or hospital
        places = case.snapshot.origins | case.snapshot.hospitals
        if (
            not target
            or origin not in places
            or target not in places
            or origin == target
            or (destination and hospital and destination != hospital)
        ):
            return error(
                422,
                "invalid_input",
                "Select two different mapped places.",
                "origin" if origin not in places else "destination",
            )
        if scene_id:
            if case.preset.run_id:
                return error(422, "invalid_input", "Choose a road closure preset.", "scene_id")
            try:
                case = with_radar(path, scene_id, case, objective == "proximity")
            except (ValueError, OSError, KeyError):
                return error(409, "version_mismatch", "Reload the radar scene.", "scene_id")
        filters = RouteFilters(
            avoid_self_crossings=avoid_self_crossings,
            avoid_mapped_water=planner or avoid_radar_water or avoid_self_crossings,
            avoid_radar_water=avoid_radar_water and bool(scene_id),
        )
        return compare(case, origin, target, objective, backup, filters)

    @router.get("/{scenario_id}/access", response_model=Access)
    def accessibility(
        context: tuple[Scenario, str | None, RouteFilters] | JSONResponse = Depends(impact_context),
    ) -> Access | JSONResponse:
        if isinstance(context, JSONResponse):
            return context
        case, destination, filters = context
        return (
            planner_access(case, destination, filters) if destination is not None else access(case)
        )

    @router.post("/{scenario_id}/access/preview", response_model=Access)
    def preview_accessibility(
        request: AccessPreview, case: Scenario | JSONResponse = Depends(select)
    ) -> Access | JSONResponse:
        if isinstance(case, JSONResponse):
            return case
        try:
            units = set(closed_units(case)) | {canonical(case.net, u) for u in request.closed_units}
            expanded = expand(case.net, units)
            group_ids = {u.removeprefix("group:") for u in units if u.startswith("group:")}
            combined = Closures(frozenset(expanded), frozenset(group_ids))
            case.net.validate(combined)
        except InvalidEdit as exc:
            return error(422, "invalid_input", str(exc), exc.field)
        except ValueError:
            return error(
                422, "invalid_input", "Select valid road segments for this study.", "closed_units"
            )
        snap = case.snapshot
        excluded = {
            e.id: e.exclusion
            for e in [*snap.origins.values(), *snap.hospitals.values()]
            if e.exclusion
        }
        origins = {i: e.node for i, e in snap.origins.items() if e.node}
        hospitals = {i: e.node for i, e in snap.hospitals.items() if e.node}
        status = "OK" if hospitals and origins else "OUTSIDE_COVERAGE"
        scenario_matrix = (
            matrix(case.net, combined, origins, hospitals, snap.study.anchor, False)
            if hospitals and origins
            else None
        )
        return Access(
            version=version(case),
            scenario=scenario_matrix,
            strict=None,
            excluded=excluded,
            status=status,
            strict_status="EVIDENCE_REQUIRED",
        )

    return router
