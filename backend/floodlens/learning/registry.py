"""Only allow known local models and the explicit threshold baseline."""

import json
from collections.abc import Callable
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ..db import ROOT
from ..prepare import checksum
from ..radar.profile import MANIFESTS, InvalidScene

_LOCAL_WEIGHTS = Path(__file__).resolve().parents[2] / "data/models"
WEIGHTS = ROOT / "data/models" if (ROOT / "data/models").is_dir() else _LOCAL_WEIGHTS
RUN = MANIFESTS / "assam-models.json"
TRAINING = json.loads((MANIFESTS / "assam-training.json").read_bytes())
EXTENSION = json.loads((MANIFESTS / "assam-extension.json").read_bytes())
EXTENDED_RUN = MANIFESTS / "assam-models-v2.json"
ADVANCED = json.loads((MANIFESTS / "india-v3-plan.json").read_bytes())
ADVANCED_RUN = MANIFESTS / "assam-models-v3.json"
TITLES = {"assam-nested-v3": "Compact U-Net++", "assam-atrous-v3": "Compact atrous decoder"}


class Detector(BaseModel):
    id: str
    name: str
    available: bool
    problem: str | None = None


def checked(name: str, *, calibrating: bool = False) -> tuple[Path, dict[str, Any]]:
    parent = EXTENSION["parents"].get(name)
    advanced = name in ADVANCED["architectures"]
    widths = ADVANCED["architectures"] if advanced else TRAINING["architectures"]
    if (parent or name) not in widths:
        raise InvalidScene("unknown_model", "Select a listed detector.", "predictor")
    inventory = ADVANCED_RUN if advanced else EXTENDED_RUN if parent else RUN
    path = WEIGHTS / (name + ".pt")
    try:
        if not path.is_file() or not inventory.is_file():
            raise ValueError("Checkpoint or model manifest is missing.")
        info = json.loads(inventory.read_bytes())
        spec = info["models"][name]
        if advanced and (info["plan"] != ADVANCED or spec["calibration"] != spec["profiles"]):
            raise ValueError("Advanced training record mismatch.")
        if parent and (
            info["extension"] != EXTENSION
            or spec["parent"] != parent
            or spec["calibration"] != spec["profiles"]
        ):
            raise ValueError("Extended training record mismatch.")
        if not calibrating and (
            info.get("operating_policy") != ("india-pooled-v3" if advanced else "assam-macro-v2")
            or not all(0 < spec["calibration"][p]["threshold"] < 1 for p in ("sigma0", "gamma0"))
        ):
            raise ValueError("Missing validated model thresholds.")
        if (
            info["config"] != TRAINING
            or spec["id"] != name
            or spec["width"] != widths[parent or name]
            or path.stat().st_size != spec["bytes"]
            or checksum(path) != spec["sha256"]
        ):
            raise ValueError("Checkpoint or configuration mismatch.")
        if not find_spec("torch"):
            raise ValueError("PyTorch CPU runtime is missing.")
        return path, info
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise InvalidScene(
            "model_unavailable",
            f"{name} unavailable. {exc} Select the threshold baseline or restore the model.",
            "predictor",
            409,
        ) from exc


def catalog() -> list[Detector]:
    results = [Detector(id="baseline", name="VV/VH threshold baseline", available=True)]
    for name in [*TRAINING["architectures"], *EXTENSION["parents"], *ADVANCED["architectures"]]:
        parent = EXTENSION["parents"].get(name)
        width = TRAINING["architectures"].get(parent or name)
        problem = None
        try:
            checked(name)
        except InvalidScene as exc:
            problem = str(exc)
        results.append(
            Detector(
                id=name,
                name=TITLES.get(
                    name, f"U-Net · {width} starting channels" + (" · extended" if parent else "")
                ),
                available=not problem,
                problem=problem,
            )
        )
    return results


def infer(
    name: str, profile: str, data: Any, tick: Callable[[float], None], *, calibrating: bool = False
) -> Any:
    path, info = checked(name, calibrating=calibrating)
    spec = info["models"][name]
    try:
        import torch

        from .model import UNet, predict
        from .networks import build

        torch.set_num_threads(TRAINING["threads"])
        payload = torch.load(path, map_location="cpu", weights_only=True)
        if (
            payload["id"] != name
            or payload["width"] != spec["width"]
            or payload["stats"] != info["stats"]
            or payload["profiles"] != spec["profiles"]
            or payload["preprocessing"] != TRAINING["preprocessing"]
            or payload["epoch"] != spec["best_epoch"]
        ):
            raise ValueError("Checkpoint metadata mismatch")
        net = (
            build(name, spec["width"]) if name in ADVANCED["architectures"] else UNet(spec["width"])
        )
        net.load_state_dict(payload["state"], strict=True)
        return predict(
            net, data, info["stats"][profile], TRAINING["patch"], TRAINING["stride"], tick
        )
    except InvalidScene:
        raise
    except (ImportError, RuntimeError, ValueError, OSError, KeyError) as exc:
        raise InvalidScene(
            "model_unavailable",
            "The selected model could not run. Verify the CPU runtime and checkpoint.",
            "predictor",
            409,
        ) from exc
