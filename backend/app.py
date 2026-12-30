import os
import shutil
from pathlib import Path
from threading import Lock

if os.environ.get("VERCEL") and not os.environ.get("FLOODLENS_DB"):
    os.environ["FLOODLENS_DB"] = "/tmp/floodlens/floodlens.sqlite3"

from floodlens.db import DB, connect, migrate
from floodlens.graph import adapter as _adapter
from floodlens.models import Study
from floodlens.prepare import DEFAULT_PLAN, prepare

_target = Path(os.environ["FLOODLENS_DB"]) if os.environ.get("FLOODLENS_DB") else DB
_seed = Path(os.environ["FLOODLENS_SEED_DIR"]) if os.environ.get("FLOODLENS_SEED_DIR") else None
_boot_lock = Lock()

with _boot_lock:
    if _seed and (_seed / "floodlens.sqlite3").is_file() and not _target.is_file():
        _target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(_seed, _target.parent, dirs_exist_ok=True)
    elif not _target.is_file() or os.environ.get("VERCEL") or os.environ.get("FLOODLENS_DB"):
        migrate(_target)
        if DEFAULT_PLAN.is_file():
            prepare(_target, DEFAULT_PLAN)

    with connect(_target) as _conn:
        _row = _conn.execute("SELECT payload FROM india_studies ORDER BY id LIMIT 1").fetchone()
    if _row:
        _study = Study.model_validate_json(_row["payload"])
        if _study.geography and _adapter.GRAPH != _study.geography.graph_sha256:
            _adapter.GRAPH = _study.geography.graph_sha256

from floodlens.api import create_app  # noqa: E402

app = create_app(_target)
