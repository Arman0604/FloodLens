import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CUSTOM_ROOT = Path(os.environ.get("FLOODLENS_CUSTOM_ROOT", ROOT / "data/local/custom"))
CUSTOM_ID = os.environ.get("FLOODLENS_CUSTOM")
CUSTOM = json.loads((CUSTOM_ROOT / CUSTOM_ID / "profile.json").read_bytes()) if CUSTOM_ID else None
BENGAL = not CUSTOM and os.environ.get("FLOODLENS_EVENT") == "bengal"
STUDY_ID = CUSTOM_ID or ("canning-v1" if BENGAL else "nagaon-v1")
DB = (
    CUSTOM_ROOT / CUSTOM_ID / "floodlens.sqlite3"
    if CUSTOM_ID
    else (
        Path(os.environ.get("FLOODLENS_BENGAL_DB", ROOT / "data/local/bengal/floodlens.sqlite3"))
        if BENGAL
        else Path(os.environ.get("FLOODLENS_DB", ROOT / "data/local/floodlens.sqlite3"))
    )
)


@contextmanager
def connect(path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path, write=True) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        scripts = sorted((HERE / "migrations").glob("*.sql"))
        if version > len(scripts):
            raise RuntimeError("Database is newer than this application")
        for index, script in enumerate(scripts, start=1):
            if index <= version:
                continue
            if not script.name.startswith(f"{index:03d}_"):
                raise RuntimeError("Migrations must be consecutive")
            statement = ""
            for line in script.read_text(encoding="utf-8").splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ""
            if statement.strip():
                raise RuntimeError(f"Incomplete migration {index}")
            conn.execute(f"PRAGMA user_version = {index}")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def reset_legacy_demo(path: Path) -> None:
    """Explicit reset only. Never remove a prepared geographic study."""
    with connect(path, write=True) as conn:
        conn.execute("DELETE FROM studies WHERE id='toy-v1' AND seeded_demo=1")
