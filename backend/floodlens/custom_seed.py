"""Seed the initial deterministic baseline scene and impact summary for a hosted custom study."""

from __future__ import annotations

from datetime import date

from .db import CUSTOM, DB, STUDY_ID
from .graph.exposure import read_impact
from .jobs import work_once
from .radar.api import deterministic_id, store, study_for
from .radar.profile import approved, sample_name


def seed_baseline() -> None:
    assert CUSTOM, "FLOODLENS_CUSTOM must be set"
    study, version = study_for(DB, STUDY_ID)
    tile = str(CUSTOM["tile"])
    acquired = date.fromisoformat(str(CUSTOM["date"]))
    sid = deterministic_id(study.id, tile, acquired, "baseline", "full")
    with approved(sample_name(tile)).open("rb") as src:
        store(DB, study, version, src, acquired, "baseline", "full", scene_id=sid)
    assert work_once(DB), "Baseline scene worker did not run"
    read_impact(DB, sid, 20)


if __name__ == "__main__":
    seed_baseline()
