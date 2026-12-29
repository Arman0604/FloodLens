import json
import logging
import time
from pathlib import Path
from uuid import uuid4

from rasterio.errors import RasterioError

from .db import connect, digest
from .graph.ranking import execute_rank
from .models import CheckRequest, Job, Study
from .radar.process import execute as process_scene
from .radar.profile import InvalidScene

LEASE = 30
MAX_ATTEMPTS = 3


def enqueue(path: Path, request: CheckRequest) -> Job | None:
    with connect(path, write=True) as conn:
        study = conn.execute(
            "SELECT digest FROM india_studies WHERE id=?", (request.study_id,)
        ).fetchone()
        if not study:
            return None
        fingerprint = digest(f"check-v1:{study['digest']}:{request.request_id}")
        conn.execute(
            """INSERT INTO jobs(id,study_id,kind,input_digest) VALUES(?,?,'study_check',?)
               ON CONFLICT(input_digest) DO NOTHING""",
            (uuid4().hex, request.study_id, fingerprint),
        )
        row = conn.execute("SELECT * FROM jobs WHERE input_digest=?", (fingerprint,)).fetchone()
        return Job(**row)


def claim(path: Path) -> Job | None:
    now = time.time()
    with connect(path, write=True) as conn:
        conn.execute(
            """UPDATE jobs SET state='failed', error_code='worker_timeout',
               message='The worker stopped responding after three attempts.'
               WHERE state='running' AND heartbeat < ? AND attempt >= ? AND study_id IN (SELECT id FROM india_studies)""",
            (now - LEASE, MAX_ATTEMPTS),
        )
        row = conn.execute(
            """UPDATE jobs SET state='running',attempt=attempt+1,heartbeat=?,progress=10
               WHERE id=(SELECT id FROM india_jobs WHERE state='queued'
                         OR (state='running' AND heartbeat < ?)
                         ORDER BY created_at, sequence LIMIT 1)
               RETURNING *""",
            (now, now - LEASE),
        ).fetchone()
        return Job(**row) if row else None


def heartbeat(path: Path, job: Job, progress: int) -> bool:
    with connect(path, write=True) as conn:
        return (
            conn.execute(
                """UPDATE jobs SET heartbeat=?, progress=?
               WHERE id=? AND attempt=? AND state='running'""",
                (time.time(), progress, job.id, job.attempt),
            ).rowcount
            == 1
        )


def finish(
    path: Path, job: Job, message: str, error: str | None = None, *, result: str | None = None
) -> None:
    with connect(path, write=True) as conn:
        # An earlier attempt cannot publish after another worker has reclaimed the job.
        if not conn.execute(
            "SELECT 1 FROM jobs WHERE id=? AND attempt=? AND state='running'",
            (job.id, job.attempt),
        ).fetchone():
            return
        output_id = None
        if not error:
            output_id = uuid4().hex
            conn.execute(
                "INSERT INTO outputs(id,job_id,result) VALUES(?,?,?)",
                (output_id, job.id, result or json.dumps({"summary": message})),
            )
        conn.execute(
            """UPDATE jobs SET state=?,progress=100,output_id=?,message=?,error_code=?
               WHERE id=?""",
            ("failed" if error else "succeeded", output_id, message, error, job.id),
        )


def check(study: Study) -> str:
    roads = study.roads
    nodes = {node for road in roads for node in (road.start, road.end)}
    if not roads or any(r.length_m <= 0 or r.start == r.end for r in roads):
        raise ValueError("Each road needs distinct endpoints and a positive length.")
    if len({r.unit for r in roads}) != len(roads):
        raise ValueError("Repeated road identifier in this study.")
    if not study.origins or not study.hospitals:
        raise ValueError("A study needs a neighbourhood and a hospital.")
    locations = study.origins + study.hospitals
    if study.geography:
        locations = [study.geography.snaps.get(key, "") for key in locations]
    if not nodes.issuperset([study.anchor, *locations]):
        raise ValueError("A study location is missing from the road network.")
    return f"{len(roads)} roads and {len(nodes)} nodes verified."


def work_once(path: Path) -> bool:
    job = claim(path)
    if not job:
        return False
    try:
        if job.kind == "stress":
            from .robust.api import process

            process(path, job)
            return True
        if job.kind == "radar":

            def update(percent: int) -> None:
                if not heartbeat(path, job, percent):
                    raise InvalidScene("lease_lost", "Another worker is processing this scene.")

            try:
                report = process_scene(path, job, update)
            except InvalidScene as exc:
                finish(path, job, str(exc), exc.code)
            except (RasterioError, OSError):
                finish(
                    path, job, "Could not decode the GeoTIFF or write its masks.", "raster_error"
                )
            else:
                finish(
                    path,
                    job,
                    f"{report.radar_cells:,} valid radar cells. Masks ready.",
                    result=report.model_dump_json(),
                )
            return True
        if job.kind in ("criticality", "recovery"):
            if heartbeat(path, job, 30):
                ranking = execute_rank(path, job)
                finish(
                    path,
                    job,
                    f"Ranked {len(ranking.ranked):,} units for {ranking.eligible} neighbourhoods.",
                    result=ranking.model_dump_json(),
                )
            return True
        with connect(path) as conn:
            payload = conn.execute(
                "SELECT payload FROM india_studies WHERE id=?", (job.study_id,)
            ).fetchone()
        if not payload or not heartbeat(path, job, 50):
            return True
        study = Study.model_validate_json(payload["payload"])
        try:
            summary = check(study)
        except ValueError as exc:
            finish(path, job, str(exc), "invalid_network")
        else:
            finish(path, job, summary)
    except Exception:
        logging.exception("Worker failed for job %s", job.id)
        finish(path, job, "Unable to complete this job. Review the worker log.", "worker_error")
    return True


def serve(path: Path) -> None:
    while True:
        if not work_once(path):
            time.sleep(0.6)
