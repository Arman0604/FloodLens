"""Fit and select v3 models using only the larger training and validation partitions."""

import json
import random
from typing import Any

import numpy as np
import torch
from torch.nn import functional as F

from ..prepare import checksum
from ..radar.profile import MANIFESTS
from .calibrate import extra_validation, threshold_curve
from .data import CONFIG, Pair, pair
from .india import samples
from .model import normalize, predict
from .networks import build
from .registry import WEIGHTS
from .train import crop

PLAN = json.loads((MANIFESTS / "india-v3-plan.json").read_bytes())


def training_stats(items: list[Pair]) -> dict[str, Any]:
    stats = {}
    for profile in ("sigma0", "gamma0"):
        pixels = np.concatenate(
            [s.raw[:, s.label >= 0] for s in items if s.profile == profile], axis=1
        )
        stats[profile] = dict(
            mean=pixels.mean(1, dtype=np.float64).tolist(),
            std=pixels.std(1, dtype=np.float64).tolist(),
            cells=pixels.shape[1],
        )
    return stats


def objective(z: torch.Tensor, y: torch.Tensor, weight: float) -> torch.Tensor:
    keep = y >= 0
    z, target = z[keep], y[keep].float()
    p = z.sigmoid()
    dice = 1 - (2 * (p * target).sum() + 1) / (p.sum() + target.sum() + 1)
    result: torch.Tensor = (1 - weight) * F.binary_cross_entropy_with_logits(
        z, target
    ) + weight * dice
    return result


class Trial:
    def __init__(self, name: str, recipe: dict[str, float], stats: dict[str, Any]):
        torch.manual_seed(PLAN["seed"])
        self.rng = random.Random(PLAN["seed"])
        self.net = build(name, PLAN["architectures"][name])
        self.opt = torch.optim.AdamW(
            self.net.parameters(), lr=recipe["lr"], weight_decay=PLAN["weight_decay"]
        )
        self.schedule = torch.optim.lr_scheduler.CosineAnnealingLR(
            self.opt, PLAN["epochs"], eta_min=PLAN["eta_min"]
        )
        self.stats = stats
        self.recipe = recipe
        self.log: list[dict[str, Any]] = []
        self.name = name

    def prediction(self, item: Pair) -> Any:
        return predict(
            self.net, item.raw, self.stats[item.profile], CONFIG["patch"], CONFIG["stride"]
        )

    def step(self, train: list[Pair], valid: list[Pair]) -> dict[str, Any]:
        self.net.train()
        losses = []
        for _ in range(PLAN["steps"]):
            batch = [
                crop(self.rng.choice(train), self.rng, PLAN["crop"]) for _ in range(PLAN["batch"])
            ]
            x = torch.from_numpy(np.stack([a for a, _ in batch]))
            y = torch.from_numpy(np.stack([b for _, b in batch]))
            self.opt.zero_grad(set_to_none=True)
            loss = objective(self.net(x), y, self.recipe["dice"])
            if not torch.isfinite(loss):
                raise ValueError("Nonfinite training loss")
            loss.backward()  # type: ignore[no-untyped-call]
            self.opt.step()
            losses.append(loss.item())
        epoch = len(self.log) + 1
        row: dict[str, Any] = dict(
            epoch=epoch, lr=self.opt.param_groups[0]["lr"], loss=sum(losses) / len(losses)
        )
        self.schedule.step()
        if epoch % PLAN["validate_every"] == 0:
            row["sigma0"] = threshold_curve(valid, self.prediction, pooled=True)
        self.log.append(row)
        print(
            self.name,
            self.recipe["lr"],
            epoch,
            round(row["loss"], 4),
            row.get("sigma0", {}).get("pooled_iou", "-"),
            flush=True,
        )
        return row


def fit(
    name: str, stats: dict[str, Any], train: list[Pair], valid: list[Pair], rtc: list[Pair]
) -> dict[str, Any]:
    trials = [Trial(name, r, stats) for r in PLAN["recipes"]]
    for trial in trials:
        for _ in range(PLAN["validate_every"]):
            trial.step(train, valid)
    winner = max(trials, key=lambda t: t.log[-1]["sigma0"]["pooled_iou"])
    best = -1.0
    profiles = {}
    epoch = 0
    width = PLAN["architectures"][name]
    path = WEIGHTS / (name + ".pt")
    temp = path.with_suffix(".candidate")
    while True:
        row = winner.log[-1]
        if "sigma0" in row and row["sigma0"]["pooled_iou"] > best:
            best = row["sigma0"]["pooled_iou"]
            epoch = row["epoch"]
            profiles = dict(sigma0=row["sigma0"], gamma0=threshold_curve(rtc, winner.prediction))
            torch.save(
                dict(
                    id=name,
                    width=width,
                    state=winner.net.state_dict(),
                    epoch=epoch,
                    stats=stats,
                    profiles=profiles,
                    preprocessing=CONFIG["preprocessing"],
                ),
                temp,
            )
        if len(winner.log) >= PLAN["epochs"]:
            break
        winner.step(train, valid)
    temp.replace(path)
    return dict(
        id=name,
        width=width,
        parameters=sum(p.numel() for p in winner.net.parameters()),
        recipe=winner.recipe,
        best_epoch=epoch,
        validation_iou=best,
        calibration=profiles,
        profiles=profiles,
        sha256=checksum(path),
        bytes=path.stat().st_size,
        trials=[dict(recipe=t.recipe, epochs=t.log) for t in trials],
    )


def main() -> None:
    torch.set_num_threads(CONFIG["threads"])
    torch.use_deterministic_algorithms(True)
    train = samples("train") + [pair(CONFIG["train"][0], "gamma0")]
    valid = samples("valid")
    rtc = [pair(CONFIG["validation"][0], "gamma0")] + [
        s for s in extra_validation() if s.profile == "gamma0"
    ]
    print("Loaded", len(train), len(valid), len(rtc), flush=True)
    stats = training_stats(train)
    for item in train:
        item.raw = normalize(item.raw, stats[item.profile])
    WEIGHTS.mkdir(exist_ok=True, parents=True)
    models = {name: fit(name, stats, train, valid, rtc) for name in PLAN["architectures"]}
    info = dict(
        config=CONFIG,
        plan=PLAN,
        operating_policy="india-pooled-v3",
        stats=stats,
        torch=str(torch.__version__),
        models=models,
        primary=max(models, key=lambda k: models[k]["validation_iou"]),
        inputs={k: v for item in train + valid + rtc for k, v in item.inputs.items()},
    )
    dest = MANIFESTS / "assam-models-v3.json"
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(info, indent=2, allow_nan=False) + "\n", encoding="utf8", newline="\n"
    )
    tmp.replace(dest)
    print("Validation winner", info["primary"], flush=True)


if __name__ == "__main__":
    main()
