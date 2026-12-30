"""Queue Phase 9 comparisons and replay archived road failures without inference."""

from __future__ import annotations

import json
import os
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ..db import connect, digest
from ..graph.adapter import STUDY
from ..models import Job
from ..radar.profile import InvalidScene
from .archive import history, publish, read_report, replay_case
from .runner import RULES, run, sources


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed: int = Field(default=42, ge=0, le=2147483647, strict=True)
    previous: str | None = None


def submit(db: Path, request: Experiment) -> Job:
    if os.environ.get("FLOODLENS_INLINE_WORKER") == "1" and not request.previous:
        for report_id in history(db):
            try:
                saved = read_report(db, report_id)
            except (InvalidScene, OSError, ValueError):
                continue
            if saved.get("seed") == request.seed and saved.get("policy") == RULES:
                with connect(db) as conn:
                    existing_job = conn.execute(
                        "SELECT * FROM jobs WHERE study_id=? AND kind='stress' AND state='succeeded' ORDER BY rowid DESC LIMIT 1",
                        (STUDY,),
                    ).fetchone()
                if existing_job:
                    return Job(**existing_job)
    if request.previous:
        old = read_report(db, request.previous)
        scenes = {v["tile"]: v["scene_id"] for v in old["views"]}
        seed = old["seed"]
    else:
        scenes = sources(db)
        seed = request.seed
    key = uuid4().hex
    with connect(db, write=True) as conn:
        existing = conn.execute(
            "SELECT * FROM jobs WHERE study_id=? AND kind='stress' AND state IN ('queued','running')",
            (STUDY,),
        ).fetchone()
        if existing:
            raise InvalidScene(
                "busy", "A stress run is already queued or running.", "study_id", 409
            )
        conn.execute(
            "INSERT INTO jobs(id,study_id,kind,input_digest) VALUES(?,?,'stress',?)",
            (key, STUDY, digest(json.dumps([key, scenes, seed, request.previous]))),
        )
        conn.execute(
            "INSERT INTO experiment_inputs(job_id,scenes,seed,previous) VALUES(?,?,?,?)",
            (key, json.dumps(scenes), seed, request.previous),
        )
        job = Job(**conn.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone())
    if os.environ.get("FLOODLENS_INLINE_WORKER") == "1":
        from ..jobs import claim

        claimed = claim(db)
        if claimed and claimed.id == job.id:
            process(db, claimed)
        with connect(db) as conn:
            done = conn.execute("SELECT * FROM jobs WHERE id=?", (job.id,)).fetchone()
        if done:
            return Job(**done)
    return job


def process(db: Path, job: Job) -> None:
    from ..jobs import finish, heartbeat

    with connect(db) as conn:
        task = conn.execute("SELECT * FROM experiment_inputs WHERE job_id=?", (job.id,)).fetchone()
    last = 0.0

    def update(pct: int) -> None:
        nonlocal last
        if monotonic() - last >= 2 or pct >= 97:
            if not heartbeat(db, job, pct):
                raise ValueError("Experiment worker changed")
            last = monotonic()

    try:
        result = run(db, json.loads(task["scenes"]), task["seed"], update)
        update(98)
        key = publish(db, result, task["previous"])
    except (OSError, ValueError, KeyError) as exc:
        finish(db, job, str(exc), "experiment_failed")
        return
    finish(db, job, "Stress comparison ready.", result=json.dumps(dict(experiment_id=key)))


class Reports(BaseModel):
    ids: list[str]
    current: Job | None


class Replay(BaseModel):
    pair: str
    synthetic: bool
    reference: bool
    full: bool
    reduced: bool
    reproduced: bool
    complete: bool


class Row(BaseModel):
    model_config = ConfigDict(extra="allow")
    model: str
    variant: str
    water: dict[str, float | int | None]
    cells: int
    excluded: int
    excluded_share: float | None
    delta: dict[str, float | None]
    roads: dict[str, Any]
    pairs: dict[str, Any]
    inference_ms: float | None = None
    pipeline_ms: float | None = None


class Results(BaseModel):
    model_config = ConfigDict(extra="allow")
    tile: str
    scene_id: str
    event: str
    results: list[Row]


class ReportCard(BaseModel):
    model_config = ConfigDict(extra="allow")
    created_at: str
    previous: str | None
    seed: int
    views: list[Results]
    failures: list[dict[str, Any]]
    limitations: list[str]
    timing: str
    origins: int
    hospitals: int
    roads: int
    pairs: int


def router(db: Path) -> APIRouter:
    api = APIRouter(prefix="/api/v1/experiments")

    @api.get("")
    def reports() -> Reports:
        with connect(db) as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE study_id=? AND kind='stress' ORDER BY rowid DESC LIMIT 1",
                (STUDY,),
            ).fetchone()
        return Reports(ids=history(db), current=Job(**row) if row else None)

    @api.post("", status_code=202)
    def launch(request: Experiment) -> Job:
        try:
            return submit(db, request)
        except InvalidScene:
            raise
        except ValueError as exc:
            raise InvalidScene("missing_input", str(exc), "scene", 409) from exc

    @api.get("/{key}", response_model_exclude_unset=True)
    def report(key: str) -> ReportCard:
        return ReportCard.model_validate(read_report(db, key))

    @api.post("/{key}/failures/{index}/replay")
    def check(key: str, index: int) -> Replay:
        try:
            return Replay(**replay_case(db, read_report(db, key), index))
        except InvalidScene:
            raise
        except (OSError, ValueError, KeyError) as exc:
            raise InvalidScene(
                "version_mismatch", "Graph, saved case or policy mismatch.", "experiment_id", 409
            ) from exc

    return api
