"""Pre-build both Nagaon (Assam) and Canning (West Bengal) databases and deterministic radar scenes."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Literal

Region = Literal["full", "nw", "ne", "sw", "se"]


def deterministic_id(study_id: str, sample: str, acquired: date, predictor: str, region: str) -> str:
    raw = f"vercel-seed-v1|{study_id}|{sample}|{acquired.isoformat()}|{predictor}|{region}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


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
    else:
        os.environ.pop("FLOODLENS_EVENT", None)
        os.environ["FLOODLENS_DB"] = str(db)
        sample = "Nagaon_20160812"
        acquired = date(2016, 8, 12)

    from floodlens.db import migrate
    from floodlens.graph import adapter
    from floodlens.graph.exposure import read_impact
    from floodlens.jobs import work_once
    from floodlens.prepare import DEFAULT_PLAN, prepare
    from floodlens.radar.api import store, study_for
    from floodlens.radar.profile import approved, sample_name

    migrate(db)
    study = prepare(db, DEFAULT_PLAN)
    if study.geography and adapter.GRAPH != study.geography.graph_sha256:
        adapter.GRAPH = study.geography.graph_sha256

    loaded, version = study_for(db, study.id)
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


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("assam", "bengal"):
        seed_one(sys.argv[1])
    else:
        for ev in ("assam", "bengal"):
            subprocess.run([sys.executable, __file__, ev], check=True)
