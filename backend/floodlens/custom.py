"""Temporary study sessions. Only the client holding a session ID can poll it."""

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Request, UploadFile

from .custom_blob import BlobStudyRequest, blob_status, build_hosted_custom
from .custom_inputs import validate
from .custom_map import build_map
from .db import ROOT, connect, migrate
from .radar.profile import InvalidScene, limits

router = APIRouter(prefix="/api/v1/custom")
map_lock = Lock()
states: dict[str, dict[str, Any]] = {}


def launch(workspace: TemporaryDirectory[str], folder: Path, profile: dict[str, Any]) -> None:
    key = folder.name
    try:
        db = folder / "floodlens.sqlite3"
        migrate(db)
        with connect(db, write=True) as conn:
            conn.execute("DROP VIEW india_studies")
            conn.execute(
                "CREATE VIEW india_studies AS SELECT * FROM studies WHERE id LIKE 'custom-%' AND seeded_demo=0"
            )
        with map_lock:
            build_map(folder, profile, db)
        (folder / "profile.json").write_text(json.dumps(profile), encoding="utf8")
        states[key] = {
            "message": f"{profile['name']} · {profile['date']} · Preparing radar and road analysis…"
        }
        env = {
            **os.environ,
            "FLOODLENS_CUSTOM": key,
            "FLOODLENS_CUSTOM_ROOT": workspace.name,
            "FLOODLENS_EVENT": "custom",
            "PYTHONUTF8": "1",
        }
        with subprocess.Popen(
            [sys.executable, "-u", "-m", "floodlens.custom_server"],
            cwd=ROOT / "backend",
            env=env,
            stdin=subprocess.PIPE,
        ) as child:
            port = folder / "port"
            while child.poll() is None and not port.exists():
                time.sleep(0.2)
            if not port.exists():
                raise RuntimeError("Unable to start the custom analysis server.")
            states[key] = {"port": int(port.read_text())}
            child.wait()
        states.pop(key, None)
    except Exception as exc:
        logging.exception("Custom study preparation failed")
        states[key] = {
            "error": str(exc)
            if isinstance(exc, (ValueError, RuntimeError))
            else "Study preparation failed. Check the map service connection and local server output."
        }
    finally:
        workspace.cleanup()


def start(
    workspace: TemporaryDirectory[str], folder: Path, profile: dict[str, Any]
) -> dict[str, str]:
    key = folder.name
    states[key] = {"message": "Resolving location and building the OpenStreetMap road network…"}
    Thread(target=launch, args=(workspace, folder, profile), daemon=True).start()
    return {"id": key}


@router.post("", status_code=202)
def create(
    radar: UploadFile, reference: UploadFile, mask: UploadFile | None = None
) -> dict[str, str]:
    workspace = TemporaryDirectory(prefix="floodlens-")
    try:
        stage = Path(workspace.name) / ("custom-" + uuid4().hex)
        stage.mkdir()
        names = {}
        for role, file in (("radar", radar), ("reference", reference), ("mask", mask)):
            if file is None:
                continue
            name = file.filename or ""
            if Path(name).suffix.lower() not in (".tif", ".tiff"):
                raise InvalidScene("format", f"Choose a .tif or .tiff file for {role}.", role)
            names[role] = Path(name).name
            with (stage / (role + ".tif")).open("xb") as dest:
                while chunk := file.file.read(1024 * 1024):
                    if dest.tell() + len(chunk) > limits().max_bytes:
                        raise InvalidScene(
                            "size", f"The {role} file exceeds the size limit.", role, 413
                        )
                    dest.write(chunk)
        try:
            profile = validate(stage, names)
        except ValueError as exc:
            raise InvalidScene("invalid_upload", str(exc), "files") from exc
        return start(workspace, stage, profile)
    except BaseException:
        workspace.cleanup()
        raise


@router.get("/blob/status")
def hosted_blob_status(request: Request) -> dict[str, bool]:
    return blob_status(dict(request.headers))


@router.post("/blob")
def create_from_blob(body: BlobStudyRequest, request: Request) -> dict[str, Any]:
    return build_hosted_custom(body, dict(request.headers))


@router.get("/{key}")
def status(key: str) -> dict[str, Any]:
    state = states.get(key)
    if not state:
        raise InvalidScene("unknown", "Session ended. Upload the files again.", "study", 404)
    if "error" in state:
        states.pop(key, None)
    return state
