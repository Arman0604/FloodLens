"""Serve a single uploaded study using the same scene, routing and experiment APIs."""

import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import date
from threading import Thread

import uvicorn
from fastapi import Request, Response

from .api import create_app
from .db import CUSTOM, DB, STUDY_ID, connect
from .jobs import serve, work_once
from .learning.registry import catalog
from .radar.api import store, study_for
from .radar.profile import approved, sample_name
from .robust.api import Experiment, submit


def prepare_scenes() -> None:
    assert CUSTOM
    study, version = study_for(DB, STUDY_ID)
    with connect(DB) as conn:
        existing = {
            r[0]
            for r in conn.execute("""SELECT json_extract(s.header,'$.predictor')
            FROM scenes s JOIN jobs j ON s.id=j.id WHERE j.state!='failed'
            AND json_extract(s.header,'$.region')='full'""")
        }
    for model in catalog():
        if model.id in existing or not model.available:
            continue
        with approved(sample_name(CUSTOM["tile"])).open("rb") as src:
            store(DB, study, version, src, date.fromisoformat(CUSTOM["date"]), model.id)
    while True:
        with connect(DB) as conn:
            row = conn.execute("""SELECT state,message FROM jobs j JOIN scenes s ON s.id=j.id
                WHERE json_extract(s.header,'$.predictor')='baseline'
                AND json_extract(s.header,'$.region')='full'
                ORDER BY j.rowid DESC LIMIT 1""").fetchone()
        if not row or row["state"] == "failed":
            raise RuntimeError(row["message"] if row else "Baseline unavailable")
        if row["state"] == "succeeded":
            break
        if not work_once(DB):
            time.sleep(1)
    with connect(DB) as conn:
        queued = conn.execute("SELECT 1 FROM jobs WHERE kind='stress'").fetchone()
    if not queued and all(m.available for m in catalog()):
        submit(DB, Experiment())


def stop_with_parent() -> None:
    # Avoid holding the buffered stdin lock while Python shuts down normally.
    os.read(sys.stdin.fileno(), 1)
    os._exit(0)


async def serve_session() -> None:
    # A pagehide beacon shortens the lease. A reload or another open tab renews it.
    app = create_app()
    expires = time.monotonic() + 180

    @app.middleware("http")
    async def lease(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        nonlocal expires
        if request.method == "POST" and request.url.path == f"/api/v1/session/{STUDY_ID}":
            expires = time.monotonic() + (30 if request.query_params.get("leave") else 600)
            return Response(status_code=204)
        return await call_next(request)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        server = uvicorn.Server(uvicorn.Config(app, access_log=False))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if task.done():
                await task
                return
            await asyncio.sleep(0.05)
        tmp = DB.parent / "port.tmp"
        tmp.write_text(str(sock.getsockname()[1]))
        tmp.replace(DB.parent / "port")
        while not task.done() and time.monotonic() < expires:
            await asyncio.sleep(1)
        server.should_exit = True
        await task


if __name__ == "__main__":
    Thread(target=stop_with_parent, daemon=True).start()
    if "--worker" in sys.argv:
        serve(DB)
        raise SystemExit
    prepare_scenes()
    # Close the worker pipe and wait for its files to be released before cleanup.
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "floodlens.custom_server", "--worker"],
        stdin=subprocess.PIPE,
    ):
        asyncio.run(serve_session())
