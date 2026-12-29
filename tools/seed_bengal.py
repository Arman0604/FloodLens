"""Run after the Canning inputs are ready, with the demo stopped."""

import os
import sys
from pathlib import Path

os.environ["FLOODLENS_EVENT"] = "bengal"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from floodlens.db import DB, migrate, connect, STUDY_ID
from floodlens.prepare import prepare
from floodlens.radar.api import (
    store,
    study_for,
    catalog,
    RTC,
    approved,
    sample_name,
    date,
    published,
)
from floodlens.jobs import work_once
from floodlens.robust.api import Experiment, submit
from floodlens.robust.archive import history


def finish(job):
    while work_once(DB):
        with connect(DB) as conn:
            row = conn.execute("SELECT state,message FROM jobs WHERE id=?", (job.id,)).fetchone()
        if row["state"] == "succeeded":
            return
        if row["state"] == "failed":
            raise ValueError(row["message"])
    raise RuntimeError("Worker unavailable")


if __name__ == "__main__":
    migrate(DB)
    prepare(DB)
    study, version = study_for(DB, STUDY_ID)
    for tile in sorted(RTC, reverse=True):
        for model in catalog():
            if not model.available:
                raise ValueError(model.problem)
            with connect(DB) as conn:
                ready = conn.execute(
                    """SELECT s.id FROM scenes s JOIN jobs j ON j.id=s.id WHERE j.state='succeeded' AND json_extract(header,'$.tile')=? AND json_extract(header,'$.predictor')=? AND json_extract(header,'$.region')='full'""",
                    (tile, model.id),
                ).fetchone()
            if ready:
                continue
            with approved(sample_name(tile)).open("rb") as f:
                job = store(
                    DB, study, version, f, date.fromisoformat(RTC[tile]["source_date"]), model.id
                )
            finish(job)
            report, _ = published(DB, job.id)
            print(tile, model.id, report.water_cells, report.new_water_cells, flush=True)
    if not history(DB):
        finish(submit(DB, Experiment()))
    print(history(DB))
