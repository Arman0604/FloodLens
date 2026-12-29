"""Offline, reproducible CPU training. Run after preparing the India working sets."""

import json
import random
from typing import Any

import numpy as np
import torch
from torch import Tensor
from torch.nn import functional as F

from ..db import ROOT
from ..prepare import checksum
from ..radar.profile import MANIFESTS
from .data import CONFIG, Pair, load_pairs, statistics
from .model import UNet, normalize, predict

OUTPUT = ROOT / "data/models"


def loss(logits: Tensor, labels: Tensor) -> Tensor:
    keep = labels >= 0
    if not keep.any():
        raise ValueError("No labelled pixels")
    z = logits[keep]
    y = labels[keep].float()
    p = z.sigmoid()
    dice = (2 * (p * y).sum() + 1) / (p.sum() + y.sum() + 1)
    return F.binary_cross_entropy_with_logits(z, y) + 1 - dice


def crop(item: Pair, rng: random.Random, side: int) -> tuple[Any, Any]:
    h, w = item.label.shape
    for _ in range(64):
        top, left = rng.randrange(h - side + 1), rng.randrange(w - side + 1)
        x = item.raw[:, top : top + side, left : left + side]
        y = item.label[top : top + side, left : left + side]
        if (y >= 0).sum() >= side * side // 4:
            if rng.randrange(2):
                x, y = x[:, :, ::-1], y[:, ::-1]
            k = rng.randrange(4)
            return np.rot90(x, k, axes=(1, 2)), np.rot90(y, k)
    raise ValueError("No usable patch")


def fit_step(net: UNet, opt: torch.optim.Optimizer, x: Tensor, y: Tensor) -> float:
    net.train()
    opt.zero_grad(set_to_none=True)
    error = loss(net(x), y)
    if not torch.isfinite(error):
        raise ValueError("Nonfinite training loss")
    error.backward()  # type: ignore[no-untyped-call]
    opt.step()
    return float(error.detach())


def overfit(item: Pair, width: int) -> list[float]:
    rng = random.Random(CONFIG["seed"])
    net = UNet(width)
    opt = torch.optim.AdamW(net.parameters(), lr=0.008)
    for _ in range(200):
        raw, truth = crop(item, rng, 64)
        if 0.2 < (truth == 1).mean() < 0.65:
            break
    else:
        raise ValueError("Missing mixed-class training patch")
    x, y = torch.from_numpy(raw.copy()[None]), torch.from_numpy(truth.copy()[None])
    errors = [fit_step(net, opt, x, y) for _ in range(CONFIG["overfit_steps"])]
    print("Overfit loss", errors[0], errors[-1], flush=True)
    if errors[-1] > 0.90 * errors[0]:
        raise ValueError("Tiny overfit check failed")
    return [errors[0], errors[-1]]


def select_threshold(probs: Any, label: Any) -> dict[str, Any]:
    valid = (label >= 0) & np.isfinite(probs)
    wet = np.sort(probs[valid & (label == 1)])
    dry = np.sort(probs[valid & (label == 0)])
    if not len(wet) or not len(dry):
        raise ValueError("Validation classes missing")
    levels = np.arange(1, 20, dtype="float32") / 20
    tp = len(wet) - np.searchsorted(wet, levels)
    fp = len(dry) - np.searchsorted(dry, levels)
    scores = tp / (len(wet) + fp)
    best = max(range(len(scores)), key=lambda i: (scores[i], -abs(i - 9)))
    return {
        "threshold": (best + 1) / 20,
        "iou": float(scores[best]),
        "labelled": len(wet) + len(dry),
        "water": len(wet),
        "tp": int(tp[best]),
        "fp": int(fp[best]),
    }


def train(
    name: str, width: int, pairs: list[Pair], validation: list[Pair], stats: dict[str, Any]
) -> dict[str, Any]:
    seed = CONFIG["seed"]
    torch.manual_seed(seed)
    tiny = overfit(pairs[0], width)
    torch.manual_seed(seed)
    rng = random.Random(seed)
    net = UNet(width)
    opt = torch.optim.AdamW(net.parameters(), lr=CONFIG["lr"], weight_decay=CONFIG["weight_decay"])
    best = -1.0
    best_epoch = 0
    log: list[dict[str, Any]] = []
    path = OUTPUT / (name + ".pt")
    tmp = path.with_suffix(".tmp")
    for epoch in range(1, CONFIG["max_epochs"] + 1):
        errors = []
        for _ in range(CONFIG["steps_per_epoch"]):
            samples = [
                crop(rng.choice(pairs), rng, CONFIG["patch"]) for _ in range(CONFIG["batch"])
            ]
            x = torch.from_numpy(np.stack([a for a, _ in samples]))
            y = torch.from_numpy(np.stack([b for _, b in samples]))
            errors.append(fit_step(net, opt, x, y))
        results = {}
        for val in validation:
            probs = predict(net, val.raw, stats[val.profile], CONFIG["patch"], CONFIG["stride"])
            results[val.profile] = select_threshold(probs, val.label)
        score = sum(x["iou"] for x in results.values()) / len(results)
        log.append(
            dict(epoch=epoch, loss=sum(errors) / len(errors), mean_iou=score, profiles=results)
        )
        print(name, epoch, round(log[-1]["loss"], 4), round(score, 4), flush=True)
        if score > best:
            best, best_epoch = score, epoch
            torch.save(
                {
                    "state": net.state_dict(),
                    "id": name,
                    "width": width,
                    "preprocessing": CONFIG["preprocessing"],
                    "stats": stats,
                    "epoch": epoch,
                    "profiles": results,
                },
                tmp,
            )
        elif epoch - best_epoch >= CONFIG["patience"]:
            break
    tmp.replace(path)
    return {
        "id": name,
        "width": width,
        "parameters": sum(p.numel() for p in net.parameters()),
        "overfit_loss": tiny,
        "best_epoch": best_epoch,
        "profiles": log[best_epoch - 1]["profiles"],
        "sha256": checksum(path),
        "bytes": path.stat().st_size,
        "epochs": log,
    }


def main() -> None:
    torch.set_num_threads(CONFIG["threads"])
    torch.use_deterministic_algorithms(True)
    OUTPUT.mkdir(exist_ok=True, parents=True)
    train_set, validation = load_pairs()
    stats = statistics(train_set)
    for p in train_set:
        p.raw = normalize(p.raw, stats[p.profile])
    print("Training statistics", stats, flush=True)
    results = {
        "config": CONFIG,
        "torch": str(torch.__version__),
        "stats": stats,
        "inputs": {k: v for p in train_set + validation for k, v in p.inputs.items()},
        "models": {
            name: train(name, width, train_set, validation, stats)
            for name, width in CONFIG["architectures"].items()
        },
    }
    (MANIFESTS / "assam-models.json").write_text(
        json.dumps(results, indent=2) + "\n", encoding="utf8", newline="\n"
    )


if __name__ == "__main__":
    main()
