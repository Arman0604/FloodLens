import os
from pathlib import Path

if os.environ.get("VERCEL") and not os.environ.get("FLOODLENS_DB"):
    os.environ["FLOODLENS_DB"] = "/tmp/floodlens/floodlens.sqlite3"

from floodlens.db import DB, migrate
from floodlens.graph import adapter as _adapter
from floodlens.prepare import DEFAULT_PLAN, prepare

_target = Path(os.environ["FLOODLENS_DB"]) if os.environ.get("FLOODLENS_DB") else DB
if not _target.is_file() or os.environ.get("VERCEL") or os.environ.get("FLOODLENS_DB"):
    migrate(_target)
    if DEFAULT_PLAN.is_file():
        _study = prepare(_target, DEFAULT_PLAN)
        if _study.geography and _adapter.GRAPH != _study.geography.graph_sha256:
            _adapter.GRAPH = _study.geography.graph_sha256

from floodlens.api import create_app  # noqa: E402

app = create_app(_target)
