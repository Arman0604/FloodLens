"""Local content-addressed experiment reports and independent routing replay."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..db import digest
from ..graph.adapter import GRAPH, load
from ..radar.profile import InvalidScene
from .failures import replay
from .metrics import transitions
from .runner import RULES, TILES, endpoints


def read_report(db: Path, key: str) -> dict[str, Any]:
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise InvalidScene("invalid_report", "Invalid report ID.", "experiment_id")
    path = db.parent / "experiments" / (key + ".json")
    if not path.is_file() or path.is_symlink():
        raise InvalidScene("unavailable", "Report unavailable.", "experiment_id", 404)
    raw = path.read_text(encoding="utf8")
    if digest(raw) != key:
        raise InvalidScene("version_mismatch", "Report checksum changed.", "experiment_id", 409)
    return dict(json.loads(raw))


def history(db: Path) -> list[str]:
    files = (db.parent / "experiments").glob("*.json")
    return [
        p.stem
        for p in sorted(files, key=lambda f: f.stat().st_mtime_ns, reverse=True)
        if re.fullmatch("[a-f0-9]{64}", p.stem) and not p.is_symlink()
    ]


def replay_case(db: Path, report: dict[str, Any], index: int) -> dict[str, Any]:
    if not 0 <= index < len(report["failures"]):
        raise InvalidScene("unavailable", "No such failure case.", "index", 404)
    case = report["failures"][index]
    snap = load(db, GRAPH)
    if (
        snap.fingerprint != report["study"]
        or report["policy"] != RULES
        or endpoints(snap).get(case["pair"]) != (case["start"], case["end"])
    ):
        raise ValueError("Graph, endpoints or routing policy mismatch")
    expected = replay(snap.network, {**case, "observed": case["expected"]}, [])
    full = replay(snap.network, case, case["original"])
    reduced = replay(snap.network, case, case["reduced"])
    return dict(
        pair=case["pair"],
        synthetic=case["synthetic"],
        reference=expected,
        full=full,
        reduced=reduced,
        reproduced=expected and full and reduced,
        complete=case["complete"],
    )


def regression(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    if any(old[k] != new[k] for k in ("policy", "study", "seed")):
        raise ValueError("Regression requires matching graph, policy and seed")
    result = []
    for a, b in zip(old["views"], new["views"], strict=True):
        if any(a[k] != b[k] for k in ("tile", "scene_id", "assets", "reference_pairs")):
            raise ValueError("Saved imagery or reference changed")
        past = {(r["model"], r["variant"]): r for r in a["results"]}
        for row in b["results"]:
            key = row["model"], row["variant"]
            before = past[key]
            changes = transitions(a["reference_pairs"], before["pair_states"], row["pair_states"])
            result.append(
                dict(
                    tile=b["tile"],
                    model=key[0],
                    variant=key[1],
                    access=changes,
                    model_changed=a["models"][key[0]] != b["models"][key[0]],
                    mask_identical=row["water_digest"] == before["water_digest"],
                    roads_identical=row["roads"] == before["roads"],
                    access_identical=row["pair_states"] == before["pair_states"],
                )
            )
    return result


def publish(db: Path, report: dict[str, Any], previous: str | None = None) -> str:
    if report["policy"] != RULES or [v["tile"] for v in report["views"]] != list(TILES):
        raise ValueError("Unexpected stress policy or development inputs")
    report["created_at"] = datetime.now(UTC).isoformat()
    report["previous"] = previous
    if previous:
        old = read_report(db, previous)
        report["regression"] = regression(old, report)
        report["routing_replays"] = [replay_case(db, old, i) for i in range(len(old["failures"]))]
    raw = json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    key = digest(raw)
    folder = db.parent / "experiments"
    folder.mkdir(exist_ok=True, parents=True)
    tmp = folder / (uuid4().hex + ".tmp")
    tmp.write_text(raw, encoding="utf8", newline="\n")
    tmp.replace(folder / (key + ".json"))
    return key
