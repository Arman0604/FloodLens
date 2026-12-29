import os
from pathlib import Path

if os.environ.get("VERCEL") and not os.environ.get("FLOODLENS_DB"):
    os.environ["FLOODLENS_DB"] = "/tmp/floodlens/floodlens.sqlite3"

from floodlens.api import create_app
from floodlens.db import DB, ROOT, migrate
from floodlens.prepare import DEFAULT_PLAN, prepare

_target = Path(os.environ["FLOODLENS_DB"]) if os.environ.get("FLOODLENS_DB") else DB
if not _target.is_file() or os.environ.get("VERCEL"):
    migrate(_target)
    if (ROOT / "manifests/nagaon.json").is_file() and DEFAULT_PLAN.is_file():
        prepare(_target, DEFAULT_PLAN)

app = create_app(_target)
