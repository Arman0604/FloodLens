"""Portable FloodLens entry points. Run from the project root with Python 3.12."""

import argparse
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
WEB = ROOT / "apps/web"
NPM = "npm.cmd" if os.name == "nt" else "npm"


def backend(*args: str) -> None:
    subprocess.run(["uv", "run", "--frozen", "--offline", *args], cwd=BACKEND, check=True)


def npm(*args: str) -> None:
    subprocess.run([NPM, *args], cwd=WEB, check=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=[
            "bootstrap",
            "demo",
            "prepare",
            "test",
            "reset",
            "contract",
            "check",
            "train",
            "extend",
            "benchmark",
            "india",
            "advance",
            "evaluate",
            "stress",
            "regression",
        ],
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifests/nagaon.json")
    args = parser.parse_args()
    if args.command == "bootstrap":
        subprocess.run(["uv", "sync", "--locked", "--extra", "ml"], cwd=BACKEND, check=True)
        npm("ci", "--no-audit", "--no-fund")
        for folder in ("raw", "prepared", "runs", "models", "exports"):
            (ROOT / "data" / folder).mkdir(parents=True, exist_ok=True)
        backend("python", "-m", "floodlens", "migrate")
        npm("run", "build")
    elif args.command == "train":
        backend("--extra", "ml", "python", "-m", "floodlens.learning.train")
        backend("--extra", "ml", "python", "-m", "floodlens.learning.calibrate")
    elif args.command in ("stress", "regression"):
        flags = ["--regression"] if args.command == "regression" else []
        backend("--extra", "ml", "python", "-m", "floodlens.robust", *flags)
    elif args.command in ("extend", "benchmark", "india", "advance", "evaluate"):
        backend("--extra", "ml", "python", "-m", "floodlens.learning." + args.command)
    elif args.command in ("test", "check"):
        if args.command == "check":
            backend("ruff", "check", "floodlens", "tests", "../manage.py")
            backend("mypy", "floodlens", "../manage.py")
            npm("run", "lint")
            npm("run", "build")
        backend("python", "-m", "pytest", "-q")
        npm("test")
    elif args.command == "prepare":
        backend("python", "-m", "floodlens", "prepare", "--manifest", str(args.manifest.resolve()))
    elif args.command == "contract":
        backend("python", "-m", "floodlens", "schema")
        npm("run", "types")
    else:
        backend("python", "-m", "floodlens", args.command, "--port", str(args.port))


if __name__ == "__main__":
    main()
