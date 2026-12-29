import argparse
import json
import subprocess
import sys
from pathlib import Path

import uvicorn

from .api import create_app
from .db import BENGAL, DB, ROOT, migrate, reset_legacy_demo
from .jobs import serve


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=["migrate", "demo", "prepare", "reset", "seed", "api", "worker", "schema"],
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if args.command == "schema":
        target = ROOT / "contracts/openapi.json"
        target.parent.mkdir(exist_ok=True)
        target.write_text(
            json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return
    migrate(DB)
    if args.command == "reset":
        reset_legacy_demo(DB)
    if args.command in {"demo", "prepare", "seed", "reset"}:
        from .prepare import DEFAULT_PLAN, prepare

        study = prepare(DB, args.manifest or DEFAULT_PLAN)
        if study.geography:
            print(
                study.id,
                study.geography.layers,
                study.geography.nodes,
                study.geography.directed_edges,
                study.geography.components,
                flush=True,
            )
    if args.command == "worker":
        serve(DB)
    if args.command in {"demo", "api"}:
        worker = None
        if args.command == "demo":
            if not (ROOT / "apps/web/dist/index.html").is_file():
                raise SystemExit("Build the web client first with python manage.py bootstrap")
            worker = subprocess.Popen([sys.executable, "-m", "floodlens", "worker"])
        peer = None
        peer_worker = None
        if (
            args.command == "demo"
            and not BENGAL
            and (ROOT / "manifests/bengal-routing.json").is_file()
        ):
            import os

            peer_db = ROOT / "data/local/bengal/floodlens.sqlite3"
            migrate(peer_db)
            prepare(peer_db, ROOT / "manifests/canning.json")
            peer_env = {**os.environ, "FLOODLENS_EVENT": "bengal"}
            peer_worker = subprocess.Popen(
                [sys.executable, "-m", "floodlens", "worker"], env=peer_env
            )
            peer = subprocess.Popen(
                [sys.executable, "-m", "floodlens", "api", "--port", str(args.port + 1)],
                env=peer_env,
            )
        try:
            uvicorn.run(create_app(), host="127.0.0.1", port=args.port)
        finally:
            for child in (peer, peer_worker):
                if child:
                    child.terminate()
                    child.wait()
            if worker:
                worker.terminate()
                worker.wait()


if __name__ == "__main__":
    main()
