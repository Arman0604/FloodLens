"""Pre-build both Nagaon (Assam) and Canning (West Bengal) databases and default radar scenes."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path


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
    scene_ids: list[str] = []
    # Seed baseline + U-Net 4 v1 (preferred by ?event=...) + U-Net++ v3 (shown first).
    for predictor in ("baseline", "assam-unet-4-v1", "assam-nested-v3"):
        with approved(sample_name(sample)).open("rb") as f:
            job = store(db, loaded, version, f, acquired, predictor, "full")
        assert work_once(db), f"Worker did not process {event}/{predictor}"
        scene_ids.append(job.id)
        print(f"seeded {event}/{predictor}: {job.id}", flush=True)

    for sid in scene_ids:
        read_impact(db, sid, 20)
        print(f"measured {event} impact: {sid}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in ("assam", "bengal"):
        seed_one(sys.argv[1])
    else:
        for ev in ("assam", "bengal"):
            subprocess.run([sys.executable, __file__, ev], check=True)
