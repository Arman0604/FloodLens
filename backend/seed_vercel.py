"""Pre-build the Nagaon study database and default 2016 radar scenes into /app/seed."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path


def main() -> None:
    seed_dir = Path(os.environ.get("FLOODLENS_SEED_DIR", "/app/seed"))
    seed_dir.mkdir(parents=True, exist_ok=True)
    db = seed_dir / "floodlens.sqlite3"
    os.environ["FLOODLENS_DB"] = str(db)

    from floodlens.db import migrate
    from floodlens.graph import adapter
    from floodlens.jobs import work_once
    from floodlens.prepare import DEFAULT_PLAN, prepare

    migrate(db)
    study = prepare(db, DEFAULT_PLAN)
    if study.geography and adapter.GRAPH != study.geography.graph_sha256:
        adapter.GRAPH = study.geography.graph_sha256

    from floodlens.graph.exposure import read_impact
    from floodlens.radar.api import store, study_for
    from floodlens.radar.profile import approved, sample_name

    loaded, version = study_for(db, study.id)
    sample = "Nagaon_20160812"
    acquired = date(2016, 8, 12)
    scene_ids: list[str] = []
    # Seed baseline + U-Net 4 v1 (preferred by ?event=assam) + U-Net++ v3 (shown first).
    for predictor in ("baseline", "assam-unet-4-v1", "assam-nested-v3"):
        with approved(sample_name(sample)).open("rb") as f:
            job = store(db, loaded, version, f, acquired, predictor, "full")
        assert work_once(db), f"Worker did not process {predictor}"
        scene_ids.append(job.id)
        print(f"seeded {predictor}: {job.id}", flush=True)

    for sid in scene_ids:
        read_impact(db, sid, 20)
        print(f"measured impact: {sid}", flush=True)


if __name__ == "__main__":
    main()
