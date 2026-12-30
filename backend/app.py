"""Single-origin container entry point. The CLI demo still serves two ports."""

import asyncio
import multiprocessing
import os
import shutil
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Mount
from starlette.types import ASGIApp, Receive, Scope, Send


def _link_or_copy(src: Path, dst: Path) -> None:
    try:
        os.symlink(src, dst)
        if dst.is_file():
            return
        dst.unlink(missing_ok=True)
    except OSError:
        pass
    shutil.copy2(src, dst)


def _seed_workspace(seed_sub: Path, target_dir: Path) -> None:
    """Copy only the writable SQLite DB and symlink immutable prepared/scene files."""
    target_dir.mkdir(parents=True, exist_ok=True)
    for item in seed_sub.iterdir():
        dest = target_dir / item.name
        if item.is_file():
            if not dest.exists():
                shutil.copy2(item, dest)
        elif item.is_dir():
            # archive.py rejects symlinks on experiment JSON reports, so copy those directly.
            copy_real = item.name == "experiments"
            dest.mkdir(parents=True, exist_ok=True)
            for root, dirs, files in os.walk(item):
                rel = Path(root).relative_to(item)
                out_dir = dest / rel
                out_dir.mkdir(parents=True, exist_ok=True)
                for d in dirs:
                    (out_dir / d).mkdir(parents=True, exist_ok=True)
                for f in files:
                    dst_file = out_dir / f
                    if not dst_file.exists():
                        if copy_real:
                            shutil.copy2(Path(root) / f, dst_file)
                        else:
                            _link_or_copy(Path(root) / f, dst_file)


def study_app(expected: str, path: Path) -> ASGIApp:
    # Each process imports its own settings, graph, presets, CRS and caches.
    # Bind the platform-specific GraphML digest before importing its consumers.
    from floodlens.db import STUDY_ID, migrate
    from floodlens.graph import adapter
    from floodlens.prepare import DEFAULT_PLAN, prepare

    if STUDY_ID != expected:
        raise RuntimeError(f"Expected {expected}, loaded {STUDY_ID}")

    seed_root = os.environ.get("FLOODLENS_SEED_DIR")
    seed_sub = (
        Path(seed_root) / ("bengal" if expected == "canning-v1" else "assam")
        if seed_root
        else None
    )
    if seed_sub and (seed_sub / "floodlens.sqlite3").is_file() and not path.is_file():
        _seed_workspace(seed_sub, path.parent)

    migrate(path)
    # Docker builds both immutable networks ahead of time. Only databases and
    # per-study results need writable storage. A source checkout can build on demand.
    package = Path(__file__).parent / "networks" / expected
    target = path.parent / "prepared" / expected
    if package.is_dir() and not target.exists():
        target.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as temp:
            shutil.copytree(package, Path(temp) / "package").rename(target)
    study = prepare(path, DEFAULT_PLAN)
    if study.id != expected or not study.geography:
        raise RuntimeError(f"Wrong study manifest for {expected}")
    adapter.GRAPH = study.geography.graph_sha256

    from floodlens.api import create_app

    return create_app(path)


def serve_bengal(sock: socket.socket, path: Path) -> None:
    os.environ["FLOODLENS_EVENT"] = "bengal"
    os.environ["FLOODLENS_BENGAL_DB"] = str(path)
    api = study_app("canning-v1", path)
    config = uvicorn.Config(api, access_log=False, proxy_headers=False, timeout_keep_alive=65)
    uvicorn.Server(config).run(sockets=[sock])


@asynccontextmanager
async def lifespan(gateway: Starlette) -> AsyncIterator[None]:
    db = Path(os.environ.get("FLOODLENS_DB", "/tmp/floodlens/floodlens.sqlite3"))
    bengal = db.parent / "bengal" / db.name
    # Bind before spawning to avoid races and expose only the gateway port.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        peer = multiprocessing.get_context("spawn").Process(
            target=serve_bengal, args=(sock, bengal), daemon=True
        )
        peer.start()
    try:
        gateway.state.assam = study_app("nagaon-v1", db)
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=120
        ) as client:
            async with asyncio.timeout(120):
                while peer.is_alive():
                    try:
                        response = await client.get("/api/v1/health")
                        response.raise_for_status()
                        break
                    except httpx.ConnectError:
                        await asyncio.sleep(0.1)
                else:
                    raise RuntimeError("Canning failed to start")
            gateway.state.bengal = client
            gateway.state.peer = peer
            yield
    finally:
        if peer.is_alive():
            peer.terminate()
        peer.join(timeout=5)
        if peer.is_alive():
            peer.kill()
            peer.join()
        peer.close()


async def bengal_api(scope: Scope, receive: Receive, send: Send) -> None:
    request = Request(scope, receive)
    state = request.app.state
    raw = scope["raw_path"]
    prefix = b"/api/bengal/v1/"
    if not raw.startswith(prefix):
        await JSONResponse({"message": "Unknown API path"}, 404)(scope, receive, send)
        return

    # Keep the target origin fixed. Preserve encoded paths, multipart boundaries,
    # content length, query strings, compressed bodies and binary range responses.
    client: httpx.AsyncClient = state.bengal
    url = client.base_url.copy_with(raw_path=b"/api/v1/" + raw[len(prefix) :])
    url = url.copy_with(query=scope["query_string"] or None)
    headers = {
        k: v
        for k, v in request.headers.items()
        if k
        in {
            "accept",
            "accept-encoding",
            "content-type",
            "content-length",
            "range",
            "if-range",
            "if-modified-since",
            "if-none-match",
        }
    }
    body = request.stream() if request.method in {"POST", "PUT", "PATCH", "DELETE"} else None
    try:
        if not state.peer.is_alive():
            raise httpx.ConnectError("Canning stopped")
        async with client.stream(request.method, url, headers=headers, content=body) as response:
            outgoing = {
                k: v
                for k, v in response.headers.items()
                if k not in {"connection", "transfer-encoding", "server", "date", "keep-alive"}
            }
            if "location" in outgoing:
                target = httpx.URL(outgoing["location"])
                outgoing["location"] = target.raw_path.decode("ascii").replace(
                    "/api/v1/", "/api/bengal/v1/", 1
                )
            reply = StreamingResponse(response.aiter_raw(), response.status_code, headers=outgoing)
            await reply(scope, receive, send)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadError, httpx.RemoteProtocolError):
        await JSONResponse({"message": "Canning is temporarily unavailable. Please retry."}, 503)(
            scope, receive, send
        )


async def assam_api(scope: Scope, receive: Receive, send: Send) -> None:
    await scope["app"].state.assam(scope, receive, send)


app = Starlette(
    lifespan=lifespan,
    routes=[Mount("/api/bengal", app=bengal_api), Mount("/", app=assam_api)],
)
