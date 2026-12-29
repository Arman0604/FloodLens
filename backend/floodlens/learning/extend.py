"""Continue the two verified v1 models, with a separate v2 checkpoint inventory."""

from __future__ import annotations

import json
import random
from typing import Any

import numpy as np
import torch

from ..prepare import checksum
from ..radar.profile import MANIFESTS
from .calibrate import extra_validation, threshold_curve
from .data import CONFIG, Pair, load_pairs, statistics
from .model import UNet, normalize, predict
from .registry import RUN, WEIGHTS, checked
from .train import crop, fit_step

PLAN = json.loads((MANIFESTS / "assam-extension.json").read_bytes())


def fit(
    name: str, parent: str, train: list[Pair], validation: list[Pair], stats: dict[str, Any]
) -> dict[str, Any]:
    source, run = checked(parent)
    old = run["models"][parent]
    torch.manual_seed(PLAN["seed"])
    rng = random.Random(PLAN["seed"])
    net = UNet(old["width"])
    state = torch.load(source, map_location="cpu", weights_only=True)
    if state["stats"] != stats or state["id"] != parent:
        raise ValueError("Training inputs or parent changed")
    net.load_state_dict(state["state"])
    opt = torch.optim.AdamW(net.parameters(), lr=PLAN["lr"], weight_decay=PLAN["weight_decay"])
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(
        opt, PLAN["extra_epochs"], eta_min=PLAN["final_lr"]
    )
    dest = WEIGHTS / (name + ".pt")
    temp = dest.with_suffix(".candidate")
    best = -1.0
    best_extra = 0
    best_profiles = {}
    log: list[dict[str, Any]] = []

    def predict_item(item: Pair) -> Any:
        return predict(net, item.raw, stats[item.profile], CONFIG["patch"], CONFIG["stride"])

    for epoch in range(1, PLAN["extra_epochs"] + 1):
        losses = []
        for _ in range(CONFIG["steps_per_epoch"]):
            samples = [
                crop(rng.choice(train), rng, CONFIG["patch"]) for _ in range(CONFIG["batch"])
            ]
            x = torch.from_numpy(np.stack([a for a, _ in samples]))
            y = torch.from_numpy(np.stack([b for _, b in samples]))
            losses.append(fit_step(net, opt, x, y))
        row: dict[str, Any] = dict(
            extra_epoch=epoch, lr=opt.param_groups[0]["lr"], loss=sum(losses) / len(losses)
        )
        schedule.step()
        if epoch % PLAN["validate_every"] == 0 or epoch == PLAN["extra_epochs"]:
            profiles = {
                k: threshold_curve([v for v in validation if v.profile == k], predict_item)
                for k in ("sigma0", "gamma0")
            }
            score = sum(p["macro_iou"] for p in profiles.values()) / len(profiles)
            row.update(score=score, calibration=profiles)
            if score > best:
                best, best_extra, best_profiles = score, epoch, profiles
                torch.save(
                    dict(
                        state=net.state_dict(),
                        id=name,
                        width=old["width"],
                        stats=stats,
                        epoch=state["epoch"] + epoch,
                        profiles=profiles,
                        preprocessing=CONFIG["preprocessing"],
                    ),
                    temp,
                )
        log.append(row)
        print(
            name, epoch, "loss", round(row["loss"], 4), "macro", row.get("score", "-"), flush=True
        )
    temp.replace(dest)
    return dict(
        id=name,
        width=old["width"],
        parameters=old["parameters"],
        parent=parent,
        parent_sha256=old["sha256"],
        parent_epoch=state["epoch"],
        extra_epochs=PLAN["extra_epochs"],
        best_extra=best_extra,
        best_epoch=state["epoch"] + best_extra,
        validation_iou=best,
        profiles=best_profiles,
        calibration=best_profiles,
        epochs=log,
        sha256=checksum(dest),
        bytes=dest.stat().st_size,
    )


def main() -> None:
    torch.set_num_threads(CONFIG["threads"])
    torch.use_deterministic_algorithms(True)
    train, validation = load_pairs()
    validation += extra_validation()
    original = json.loads(RUN.read_bytes())
    stats = statistics(train)
    if stats != original["stats"]:
        raise ValueError("Training normalization changed")
    inputs = {k: v for item in train + validation for k, v in item.inputs.items()}
    if inputs != {**original["inputs"], **original["calibration_inputs"]}:
        raise ValueError("Inputs differ from v1")
    for item in train:
        item.raw = normalize(item.raw, stats[item.profile])
    models = {}
    for name, parent in PLAN["parents"].items():
        models[name] = fit(name, parent, train, validation, stats)
    result = dict(
        config=CONFIG,
        extension=PLAN,
        stats=stats,
        models=models,
        torch=str(torch.__version__),
        operating_policy="assam-macro-v2",
        inputs=inputs,
    )
    target = MANIFESTS / "assam-models-v2.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8", newline="\n")
    tmp.replace(target)


if __name__ == "__main__":
    main()
