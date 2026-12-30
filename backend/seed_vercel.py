"""Pre-build both Nagaon (Assam) and Canning (West Bengal) databases and deterministic radar scenes."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Literal

Region = Literal["full", "nw", "ne", "sw", "se"]


def seed_one(event: str) -> None:
    seed_root = Path(os.environ.get("FLOODLENS_SEED_DIR", "/app/seed"))
    sub = seed_root / event
    sub.mkdir(parents=True, exist_ok=True)
    db = sub / "floodlens.sqlite3"
    if event == "bengal":
        os.environ["FLOODLENS_EVENT"] = "bengal"
        os.environ["FLOODLENS_BENGAL_DB"] = str(db)
        sample = "Canning_20200525"
        acquired = date(2020, 5, 25)
        secondary: tuple[str, date] | None = ("Canning_20200531", date(2020, 5, 31))
    else:
        os.environ.pop("FLOODLENS_EVENT", None)
        os.environ["FLOODLENS_DB"] = str(db)
        sample = "Nagaon_20160812"
        acquired = date(2016, 8, 12)
        secondary = ("Nagaon_20220618", date(2022, 6, 18))

    from floodlens.db import migrate
    from floodlens.graph import adapter
    from floodlens.graph.exposure import read_impact
    from floodlens.jobs import work_once
    from floodlens.prepare import DEFAULT_PLAN, prepare
    from floodlens.radar.api import deterministic_id, store, study_for
    from floodlens.radar.profile import approved, sample_name
    from floodlens.robust.api import Experiment
    from floodlens.robust.api import submit as submit_stress

    migrate(db)
    study = prepare(db, DEFAULT_PLAN)
    if study.geography and adapter.GRAPH != study.geography.graph_sha256:
        adapter.GRAPH = study.geography.graph_sha256

    loaded, version = study_for(db, study.id)
    # Seed secondary baseline scene first so Stress Tests work out of the box
    # without touching redistribution-unresolved Sen1Floods11 tiles.
    if secondary is not None:
        sec_sample, sec_date = secondary
        sec_sid = deterministic_id(study.id, sec_sample, sec_date, "baseline", "full")
        with approved(sample_name(sec_sample)).open("rb") as f:
            store(db, loaded, version, f, sec_date, "baseline", "full", scene_id=sec_sid)
        assert work_once(db), f"Worker did not process {event}/baseline/full/{sec_sample}"
        print(f"seeded {event}/baseline/full ({sec_sample}): {sec_sid}", flush=True)

    # Seed all 5 areas (full + 4 quadrants) with deterministic IDs so every
    # Vercel container instance serves identical scene IDs across cold starts.
    plan: list[tuple[str, Region]] = []
    for region in ("nw", "ne", "sw", "se"):
        reg: Region = region
        plan.append(("baseline", reg))
        plan.append(("assam-unet-4-v1", reg))
    plan.extend(
        [
            ("baseline", "full"),
            ("assam-unet-4-v1", "full"),
            ("assam-nested-v3", "full"),
        ]
    )

    scene_ids: list[str] = []
    for predictor, reg in plan:
        sid = deterministic_id(study.id, sample, acquired, predictor, reg)
        with approved(sample_name(sample)).open("rb") as f:
            job = store(db, loaded, version, f, acquired, predictor, reg, scene_id=sid)
        assert work_once(db), f"Worker did not process {event}/{predictor}/{reg}"
        scene_ids.append(job.id)
        print(f"seeded {event}/{predictor}/{reg}: {job.id}", flush=True)

    for sid in scene_ids:
        read_impact(db, sid, 20)
    print(f"measured {event} impact for {len(scene_ids)} scenes", flush=True)

    # Pre-build the Stress Tests comparison report so opening Stress Tests on Vercel is instant.
    stress_job = submit_stress(db, Experiment(seed=42))
    if stress_job.state in ("queued", "running"):
        assert work_once(db), f"Worker did not process {event} stress test"
    else:
        assert stress_job.state == "succeeded", stress_job.message or stress_job.state
    print(f"seeded {event} stress comparison ({stress_job.state})", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("assam", "bengal"):
        seed_one(sys.argv[1])
    else:
        for ev in ("assam", "bengal"):
            subprocess.run([sys.executable, __file__, ev], check=True)
