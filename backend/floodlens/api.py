from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .db import CUSTOM, DB, ROOT, connect
from .graph.api import endpoints
from .graph.disruptions import router as disruptions_router
from .graph.impact import router as impact_router
from .jobs import enqueue
from .layers import routes
from .models import CheckRequest, Health, Job, Problem, Study
from .radar.api import router as radar_router
from .radar.profile import InvalidScene, limits
from .robust.api import router as experiments


def problem(status: int, code: str, message: str, field: str) -> JSONResponse:
    return JSONResponse(Problem(code=code, message=message, field=field).model_dump(), status)


def create_app(path: Path = DB) -> FastAPI:
    api = FastAPI(title="FloodLens", version="1.0.0", docs_url=None, redoc_url=None)
    api.add_middleware(GZipMiddleware, minimum_size=4096, compresslevel=3)
    if not CUSTOM:
        from .custom import router as custom_router

        api.include_router(custom_router)
    api.include_router(routes(path))
    api.include_router(endpoints(path))
    api.include_router(radar_router(path))
    api.include_router(impact_router(path))
    api.include_router(disruptions_router(path))
    api.include_router(experiments(path))
    base = "/api/v1"

    @api.middleware("http")
    async def bound_upload(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        custom = request.url.path.rstrip("/") == "/api/v1/custom"
        if request.method == "POST" and (
            custom or request.url.path.rstrip("/").endswith("/scenes")
        ):
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or request.headers.get("transfer-encoding"):
                return problem(
                    411, "length_required", "Supply the multipart content length.", "radar"
                )
            if int(length) > (3 if custom else 1) * limits().max_bytes + 65536:
                return problem(
                    413, "too_large", "Upload exceeds the configured byte limit.", "radar"
                )
        return await call_next(request)

    @api.exception_handler(InvalidScene)
    async def scene_error(request: Request, exc: InvalidScene) -> JSONResponse:
        return problem(exc.status, exc.code, str(exc), exc.field)

    @api.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        issue = exc.errors()[0]
        return problem(422, "invalid_input", issue["msg"], str(issue["loc"][-1]))

    @api.get(f"{base}/health")
    def health() -> Health:
        with connect(path) as conn:
            conn.execute("SELECT id FROM india_studies LIMIT 1")
        return Health(status="ok")

    @api.get(f"{base}/studies", response_model=list[Study])
    def studies() -> Response:
        with connect(path) as conn:
            rows = conn.execute("SELECT payload FROM india_studies ORDER BY id").fetchall()
        cache_control = "private, max-age=300" if CUSTOM else "public, max-age=300"
        body = "[" + ",".join(str(row["payload"]) for row in rows) + "]"
        return Response(
            body,
            media_type="application/json",
            headers={"Cache-Control": cache_control},
        )

    errors: dict[int | str, dict[str, Any]] = {404: {"model": Problem}, 422: {"model": Problem}}

    @api.post(f"{base}/jobs", status_code=202, response_model=Job, responses=errors)
    def submit(request: CheckRequest) -> Job | JSONResponse:
        job = enqueue(path, request)
        return job or problem(404, "unknown_study", "Study version not found.", "study_id")

    @api.get(f"{base}/jobs", responses={422: {"model": Problem}})
    def recent(study_id: str, limit: int = Query(10, ge=1, le=100)) -> list[Job]:
        with connect(path) as conn:
            rows = conn.execute(
                "SELECT * FROM india_jobs WHERE study_id=? ORDER BY created_at DESC,sequence DESC LIMIT ?",
                (study_id, limit),
            )
            return [Job(**row) for row in rows]

    @api.get(base + "/jobs/{job_id}", response_model=Job, responses=errors)
    def retrieve(job_id: str) -> Job | JSONResponse:
        with connect(path) as conn:
            row = conn.execute("SELECT * FROM india_jobs WHERE id=?", (job_id,)).fetchone()
            if row:
                return Job(**row)
        return problem(404, "unknown_job", "Job not found.", "job_id")

    dist = ROOT / "apps/web/dist"
    if (dist / "index.html").is_file():
        api.mount("/", StaticFiles(directory=dist, html=True))
    return api
