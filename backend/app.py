"""Single-origin container entry point. The CLI demo still serves two ports."""

import asyncio
import multiprocessing
import os
import re
import shutil
import socket
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from fastapi import Response
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Mount
from starlette.types import ASGIApp, Receive, Scope, Send

CUSTOM_ID_RE = re.compile(r"^custom-[a-f0-9]{16,32}$")
MAX_ACTIVE_CUSTOM = 1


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


def serve_custom(sock: socket.socket, custom_id: str, custom_root: Path) -> None:
    os.environ["FLOODLENS_CUSTOM"] = custom_id
    os.environ["FLOODLENS_CUSTOM_ROOT"] = str(custom_root)
    os.environ["FLOODLENS_EVENT"] = "custom"
    os.environ["FLOODLENS_INLINE_WORKER"] = "1"
    from floodlens.api import create_app
    from floodlens.db import DB, STUDY_ID

    if STUDY_ID != custom_id:
        raise RuntimeError(f"Expected {custom_id}, loaded {STUDY_ID}")
    api = create_app(DB)

    @api.middleware("http")
    async def hosted_session(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method == "POST" and request.url.path == f"/api/v1/session/{custom_id}":
            return Response(status_code=204)
        return await call_next(request)

    config = uvicorn.Config(api, access_log=False, proxy_headers=False, timeout_keep_alive=65)
    uvicorn.Server(config).run(sockets=[sock])


def _stop_process(peer: multiprocessing.process.BaseProcess) -> None:
    if peer.is_alive():
        peer.terminate()
    peer.join(timeout=5)
    if peer.is_alive():
        peer.kill()
        peer.join()
    peer.close()


async def _wait_for_health(client: httpx.AsyncClient, peer: multiprocessing.process.BaseProcess, name: str) -> None:
    async with asyncio.timeout(120):
        while peer.is_alive():
            try:
                response = await client.get("/api/v1/health")
                response.raise_for_status()
                return
            except httpx.ConnectError:
                await asyncio.sleep(0.1)
        raise RuntimeError(f"{name} failed to start")


async def _proxy_request(
    scope: Scope,
    receive: Receive,
    send: Send,
    client: httpx.AsyncClient,
    peer: multiprocessing.process.BaseProcess,
    prefix: bytes,
    label: str,
) -> None:
    request = Request(scope, receive)
    raw = scope["raw_path"]
    if not raw.startswith(prefix):
        await JSONResponse({"message": "Unknown API path"}, 404)(scope, receive, send)
        return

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
            "x-vercel-oidc-token",
        }
    }
    body = request.stream() if request.method in {"POST", "PUT", "PATCH", "DELETE"} else None
    prefix_text = prefix.decode("ascii")
    try:
        if not peer.is_alive():
            raise httpx.ConnectError(f"{label} stopped")
        async with client.stream(request.method, url, headers=headers, content=body) as response:
            outgoing = {
                k: v
                for k, v in response.headers.items()
                if k not in {"connection", "transfer-encoding", "server", "date", "keep-alive"}
            }
            if "location" in outgoing:
                target = httpx.URL(outgoing["location"])
                outgoing["location"] = target.raw_path.decode("ascii").replace(
                    "/api/v1/", prefix_text, 1
                )
            reply = StreamingResponse(response.aiter_raw(), response.status_code, headers=outgoing)
            await reply(scope, receive, send)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadError, httpx.RemoteProtocolError):
        await JSONResponse({"message": f"{label} is temporarily unavailable. Please retry."}, 503)(
            scope, receive, send
        )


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
    gateway.state.customs = OrderedDict()
    gateway.state.custom_lock = asyncio.Lock()
    try:
        gateway.state.assam = study_app("nagaon-v1", db)
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=180
        ) as client:
            await _wait_for_health(client, peer, "Canning")
            gateway.state.bengal = client
            gateway.state.peer = peer
            yield
    finally:
        for entry in list(gateway.state.customs.values()):
            await entry["client"].aclose()
            _stop_process(entry["peer"])
        gateway.state.customs.clear()
        _stop_process(peer)


async def bengal_api(scope: Scope, receive: Receive, send: Send) -> None:
    state = scope["app"].state
    await _proxy_request(scope, receive, send, state.bengal, state.peer, b"/api/bengal/v1/", "Canning")


async def _ensure_custom_entry(
    state: object, custom_id: str, request_headers: dict[str, str]
) -> dict[str, object]:
    customs: OrderedDict[str, dict[str, object]] = getattr(state, "customs")
    lock: asyncio.Lock = getattr(state, "custom_lock")
    async with lock:
        entry = customs.get(custom_id)
        if entry is not None:
            peer: multiprocessing.process.BaseProcess = entry["peer"]  # type: ignore[assignment]
            if peer.is_alive():
                customs.move_to_end(custom_id)
                return entry
            client: httpx.AsyncClient = entry["client"]  # type: ignore[assignment]
            await client.aclose()
            _stop_process(peer)
            customs.pop(custom_id, None)

        from floodlens.custom_blob import ensure_local_custom, hosted_custom_root

        custom_root = hosted_custom_root()
        await asyncio.to_thread(ensure_local_custom, custom_id, custom_root, request_headers)

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            peer = multiprocessing.get_context("spawn").Process(
                target=serve_custom, args=(sock, custom_id, custom_root), daemon=True
            )
            peer.start()
        client = httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=280
        )
        try:
            await _wait_for_health(client, peer, custom_id)
        except BaseException:
            await client.aclose()
            _stop_process(peer)
            raise
        while len(customs) >= MAX_ACTIVE_CUSTOM:
            old_id, old_entry = customs.popitem(last=False)
            await old_entry["client"].aclose()  # type: ignore[attr-defined]
            _stop_process(old_entry["peer"])  # type: ignore[arg-type]
            shutil.rmtree(custom_root / old_id, ignore_errors=True)
        entry = {"peer": peer, "client": client}
        customs[custom_id] = entry
        return entry


async def custom_api(scope: Scope, receive: Receive, send: Send) -> None:
    raw: bytes = scope["raw_path"]
    prefix = b"/api/custom/"
    if not raw.startswith(prefix):
        await JSONResponse({"message": "Unknown custom API path"}, 404)(scope, receive, send)
        return
    rest = raw[len(prefix) :]
    parts = rest.split(b"/", 2)
    if len(parts) < 3 or parts[1] != b"v1":
        await JSONResponse({"message": "Unknown custom API path"}, 404)(scope, receive, send)
        return
    custom_id = parts[0].decode("ascii", "ignore")
    if not CUSTOM_ID_RE.fullmatch(custom_id):
        await JSONResponse({"message": "Invalid custom study ID."}, 404)(scope, receive, send)
        return
    if scope["method"] == "POST" and parts[2].split(b"?", 1)[0] == f"session/{custom_id}".encode(
        "ascii"
    ):
        await Response(status_code=204)(scope, receive, send)
        return
    req_headers = dict(Request(scope, receive).headers)
    try:
        entry = await _ensure_custom_entry(scope["app"].state, custom_id, req_headers)
    except Exception as exc:
        status = getattr(exc, "status", 503)
        message = str(exc) or "Unable to open this custom study."
        await JSONResponse({"message": message}, status)(scope, receive, send)
        return
    await _proxy_request(
        scope,
        receive,
        send,
        entry["client"],  # type: ignore[arg-type]
        entry["peer"],  # type: ignore[arg-type]
        f"/api/custom/{custom_id}/v1/".encode("ascii"),
        "Custom study",
    )


async def assam_api(scope: Scope, receive: Receive, send: Send) -> None:
    await scope["app"].state.assam(scope, receive, send)


app = Starlette(
    lifespan=lifespan,
    routes=[
        Mount("/api/bengal", app=bengal_api),
        Mount("/api/custom", app=custom_api),
        Mount("/", app=assam_api),
    ],
)
