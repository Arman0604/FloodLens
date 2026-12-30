"""Validated multipart uploads and local catalogue replay."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, BinaryIO
from uuid import uuid4

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ..db import BENGAL, CUSTOM, STUDY_ID, connect
from ..layers import error
from ..learning.registry import Detector, catalog, checked
from ..models import Job, Problem, Study
from ..prepare import checksum
from .process import Report, input_digest
from .profile import (
    MANIFESTS,
    PLAN,
    RAW,
    REGION_LABELS,
    RTC,
    Header,
    InvalidScene,
    Limits,
    Region,
    RegionInfo,
    approved,
    bounds_overlap,
    inspect,
    limits,
    region_bounds,
    region_catalog,
    sample_name,
)

TILES = (
    tuple(RTC)
    if BENGAL or CUSTOM
    else (*RTC, *json.loads((MANIFESTS / "nagaon.json").read_bytes())["footprints"])
)


class Scene(BaseModel):
    job: Job
    header: Header


class Inventory(BaseModel):
    detectors: list[Detector]
    regions: list[RegionInfo]
    samples: list[str]
    sample_dates: dict[str, date]
    acquired: date
    limits: Limits
    scenes: list[Scene]


def study_for(db: Path, id: str) -> tuple[Study, str]:
    with connect(db) as conn:
        row = conn.execute("SELECT payload,digest FROM india_studies WHERE id=?", (id,)).fetchone()
    if id != STUDY_ID or not row:
        raise InvalidScene("unsupported_study", "Choose the prepared study.", "study_id")
    return Study.model_validate_json(row["payload"]), row["digest"]


def store(
    db: Path,
    study: Study,
    version: str,
    stream: BinaryIO,
    acquired: date,
    predictor: str,
    region: Region = "full",
    scene_id: str | None = None,
) -> Job:
    geo = study.geography
    assert geo
    home = db.parent / "scenes"
    home.mkdir(parents=True, exist_ok=True)
    uid = scene_id or uuid4().hex
    with TemporaryDirectory(dir=home) as scratch:
        staged = Path(scratch) / "scene"
        staged.mkdir()
        path = staged / "input.tif"
        cap = limits().max_bytes
        with path.open("xb") as out:
            while chunk := stream.read(1024 * 1024):
                if out.tell() + len(chunk) > cap:
                    raise InvalidScene(
                        "too_large", "GeoTIFF exceeds the upload byte limit.", status=413
                    )
                out.write(chunk)
        policy = checked(predictor)[1]["operating_policy"] if predictor != "baseline" else None
        header = inspect(path, acquired, geo.bounds).model_copy(
            update={"predictor": predictor, "decision_policy": policy, "region": region}
        )
        if region != "full" and not bounds_overlap(
            header.bounds, region_bounds(geo.bounds, region)
        ):
            raise InvalidScene(
                "no_overlap",
                f"Selected radar source does not overlap {REGION_LABELS[region]}.",
                "region",
            )
        fingerprint = input_digest(version, header, uid)
        destination = home / uid
        try:
            with connect(db, write=True) as conn:
                conn.execute(
                    "INSERT INTO jobs(id,study_id,kind,input_digest) VALUES(?,?,?,?)",
                    (uid, study.id, "radar", fingerprint),
                )
                conn.execute(
                    "INSERT INTO scenes(id,study_id,study_digest,header) VALUES(?,?,?,?)",
                    (uid, study.id, version, header.model_dump_json()),
                )
                job = Job(**conn.execute("SELECT * FROM jobs WHERE id=?", (uid,)).fetchone())
                staged.rename(destination)
        except Exception:
            if destination.exists() and not staged.exists():
                destination.rename(staged)
            raise
        return job


def deterministic_id(
    study_id: str, sample: str, acquired: date, predictor: str, region: str
) -> str:
    raw = f"vercel-seed-v1|{study_id}|{sample}|{acquired.isoformat()}|{predictor}|{region}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


_LOCKS_GUARD = threading.Lock()
_SCENE_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_HOSTED_REGIONS: tuple[Region, ...] = ("full", "nw", "ne", "sw", "se")


def _scene_lock(db: Path, scene_id: str) -> threading.Lock:
    key = (str(db.resolve()), scene_id)
    with _LOCKS_GUARD:
        lock = _SCENE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _SCENE_LOCKS[key] = lock
        return lock


def _catalog_spec_for_id(scene_id: str) -> tuple[str, date, str, Region] | None:
    if os.environ.get("FLOODLENS_INLINE_WORKER") != "1":
        return None
    detectors = [d.id for d in catalog() if d.available]
    for sample in TILES:
        if not CUSTOM:
            raw_path = RAW / ("phase51" if sample in RTC else "") / sample_name(sample)
            if not raw_path.is_file():
                continue
        acquired = date.fromisoformat(
            str(CUSTOM["date"])
            if CUSTOM
            else RTC[sample]["source_date"]
            if sample in RTC
            else PLAN["s1_date"]
        )
        for predictor in detectors:
            for reg in _HOSTED_REGIONS:
                if deterministic_id(STUDY_ID, sample, acquired, predictor, reg) == scene_id:
                    return (sample, acquired, predictor, reg)
    return None


def _existing_job(db: Path, scene_id: str, version: str | None = None) -> tuple[Job, str] | None:
    with connect(db) as conn:
        row = conn.execute(
            "SELECT j.*, s.study_digest FROM jobs j JOIN scenes s ON s.id=j.id WHERE j.id=?",
            (scene_id,),
        ).fetchone()
    if not row:
        return None
    if version is not None and row["study_digest"] != version:
        return None
    return Job(**{k: row[k] for k in Job.model_fields}), str(row["study_digest"])


def _ensure_catalog_scene(db: Path, scene_id: str) -> bool:
    spec = _catalog_spec_for_id(scene_id)
    if spec is None:
        return False
    sample, acquired, predictor, reg = spec
    with _scene_lock(db, scene_id):
        found = _existing_job(db, scene_id)
        if found is not None:
            return found[0].state == "succeeded"
        try:
            study, version = study_for(db, STUDY_ID)
            with approved(sample_name(sample)).open("rb") as file:
                job = store(db, study, version, file, acquired, predictor, reg, scene_id=scene_id)
            finished = _finish_inline(db, job)
            return finished.state == "succeeded"
        except sqlite3.IntegrityError:
            found = _existing_job(db, scene_id)
            return found is not None and found[0].state == "succeeded"
        except (InvalidScene, OSError, ValueError):
            return False


def _query_published(db: Path, scene_id: str) -> sqlite3.Row | None:
    with connect(db) as conn:
        row: sqlite3.Row | None = conn.execute(
            """SELECT o.result,j.attempt,s.study_digest,t.digest FROM scenes s
            JOIN india_studies t ON t.id=s.study_id JOIN jobs j ON j.id=s.id JOIN outputs o ON j.output_id=o.id
            WHERE s.id=? AND j.state='succeeded'""",
            (scene_id,),
        ).fetchone()
    return row


def published(db: Path, scene_id: str) -> tuple[Report, Path]:
    row = _query_published(db, scene_id)
    if not row and _ensure_catalog_scene(db, scene_id):
        row = _query_published(db, scene_id)
    if not row:
        raise InvalidScene("unavailable", "No completed result for this scene.", "scene_id", 404)
    if row["digest"] != row["study_digest"]:
        raise InvalidScene("version_mismatch", "Study version changed.", "scene_id", 409)
    return Report.model_validate_json(row["result"]), db.parent / "scenes" / scene_id / str(
        row["attempt"]
    )


def _finish_inline(db: Path, job: Job) -> Job:
    if os.environ.get("FLOODLENS_INLINE_WORKER") != "1":
        return job
    from ..jobs import work_once

    while True:
        with connect(db) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job.id,)).fetchone()
        if not row or row["state"] not in ("queued", "running"):
            return Job(**row) if row else job
        if not work_once(db):
            return Job(**row)


def router(db: Path) -> APIRouter:
    api = APIRouter(
        prefix="/api/v1", responses={n: {"model": Problem} for n in (404, 409, 413, 422)}
    )

    @api.get("/studies/{study_id}/scenes")
    def inventory(study_id: str) -> Inventory:
        study, _ = study_for(db, study_id)
        assert study.geography
        with connect(db) as conn:
            rows = conn.execute(
                """SELECT s.header,j.* FROM scenes s JOIN jobs j ON j.id=s.id
                WHERE s.study_id=? ORDER BY s.rowid DESC""",
                (study_id,),
            )
            scenes = [
                Scene(job=Job(**r), header=Header.model_validate_json(r["header"])) for r in rows
            ]
        dates = {
            t: date.fromisoformat(RTC[t]["source_date"] if t in RTC else PLAN["s1_date"])
            for t in TILES
            if CUSTOM or (RAW / ("phase51" if t in RTC else "") / sample_name(t)).is_file()
        }
        return Inventory(
            detectors=catalog(),
            regions=region_catalog(study.geography.bounds),
            samples=list(dates),
            sample_dates=dates,
            acquired=date.fromisoformat(
                CUSTOM["date"] if CUSTOM else "2020-05-25" if BENGAL else PLAN["s1_date"]
            ),
            limits=limits(),
            scenes=scenes,
        )

    @api.post("/studies/{study_id}/scenes", status_code=202)
    def upload(
        study_id: str,
        acquired: Annotated[date, Form()],
        radar: Annotated[UploadFile | None, File()] = None,
        sample: Annotated[str | None, Form()] = None,
        graph_sha256: Annotated[str | None, Form()] = None,
        predictor: Annotated[str, Form()] = "baseline",
        region: Annotated[Region, Form()] = "full",
    ) -> Job:
        study, version = study_for(db, study_id)
        if not study.geography or graph_sha256 not in (None, study.geography.graph_sha256):
            raise InvalidScene(
                "version_mismatch", "Reload the study before uploading.", "graph_sha256", 409
            )
        if bool(radar) == bool(sample):
            raise InvalidScene("source_required", "Choose one GeoTIFF or local tile.")
        if CUSTOM and radar:
            raise InvalidScene("source_required", "Use the uploaded scene or create another study.")
        if radar:
            return _finish_inline(db, store(db, study, version, radar.file, acquired, predictor, region))
        if not sample or sample not in TILES:
            raise InvalidScene("unknown_tile", "Choose a listed radar tile.", "sample")
        if os.environ.get("FLOODLENS_INLINE_WORKER") == "1":
            sid = deterministic_id(study.id, sample, acquired, predictor, region)
            with _scene_lock(db, sid):
                found = _existing_job(db, sid, version)
                if found is not None:
                    existing_job = found[0]
                    if existing_job.state == "succeeded":
                        return existing_job
                    if existing_job.state == "failed":
                        raise InvalidScene(
                            existing_job.error_code or "unavailable",
                            existing_job.message or "Scene processing failed.",
                            "scene_id",
                        )
                    return _finish_inline(db, existing_job)
                try:
                    with approved(sample_name(sample)).open("rb") as file:
                        return _finish_inline(
                            db,
                            store(db, study, version, file, acquired, predictor, region, scene_id=sid),
                        )
                except sqlite3.IntegrityError:
                    found = _existing_job(db, sid, version)
                    if found is not None:
                        return found[0]
                    raise
        with approved(sample_name(sample)).open("rb") as file:
            return _finish_inline(db, store(db, study, version, file, acquired, predictor, region))

    @api.get("/runs/{scene_id}")
    @api.get("/scenes/{scene_id}")
    def report(scene_id: str) -> Report:
        return published(db, scene_id)[0]

    @api.get("/runs/{scene_id}/layers/{name}", response_class=Response)
    @api.get("/scenes/{scene_id}/artifacts/{name}", response_class=Response)
    def artifact(scene_id: str, name: str) -> Response:
        result, folder = published(db, scene_id)
        if name == "manifest.json":
            return Response(
                result.model_dump_json(indent=2),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{scene_id}-manifest.json"'},
            )
        item = next((v for v in result.artifacts if v.name == name), None)
        if not item:
            return error(404, "unknown_layer", "No such scene artifact.", "name")
        path = folder / name
        if not path.is_file() or checksum(path) != item.sha256:
            return error(
                409, "version_mismatch", "The published artifact is missing or changed.", "name"
            )
        cache_control = "private, max-age=3600" if CUSTOM else "public, max-age=86400, immutable"
        if name == "preview.png":
            return FileResponse(path, media_type="image/png", headers={"Cache-Control": cache_control})
        return FileResponse(
            path,
            media_type="image/tiff",
            filename=f"{scene_id}-{name}",
            headers={"Cache-Control": cache_control},
        )

    return api
