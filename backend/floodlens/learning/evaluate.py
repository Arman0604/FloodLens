"""Freeze the comparison before fetching the official India test pairs."""

import json
from pathlib import Path
from typing import Any

import numpy as np

from ..prepare import checksum
from ..radar.dual import score
from ..radar.profile import MANIFESTS
from .benchmark import otsu
from .india import fetch, partitions, samples
from .registry import ADVANCED, ADVANCED_RUN, EXTENDED_RUN, RUN, catalog, checked, infer

LOCK = MANIFESTS / "india-v3-freeze.json"
REPORT = MANIFESTS / "india-v3-test-results.json"


def write(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8", newline="\n"
    )
    tmp.replace(path)


def freeze() -> dict[str, Any]:
    chips = partitions()["test"]
    specs = {}
    for det in catalog():
        if det.id == "baseline":
            continue
        _, run = checked(det.id)
        model = run["models"][det.id]
        specs[det.id] = dict(
            sha256=model["sha256"], threshold=model["calibration"]["sigma0"]["threshold"]
        )
    dual = MANIFESTS / "dual-baseline.json"
    record = dict(
        chips=chips,
        primary=json.loads(ADVANCED_RUN.read_bytes())["primary"],
        models=specs,
        baseline_db=json.loads(dual.read_bytes())["sigma0"]["threshold_db"],
        otsu="256 bins, finite VH per chip, below selected bin boundary",
        metric=ADVANCED["evaluation"],
        hashes={
            p.name: checksum(p)
            for p in [
                RUN,
                EXTENDED_RUN,
                ADVANCED_RUN,
                dual,
                MANIFESTS / "india-v3-inputs.json",
                MANIFESTS / "india-v3-plan.json",
            ]
        },
    )
    if LOCK.exists():
        if json.loads(LOCK.read_bytes()) != record:
            raise ValueError("Evaluation frozen. Models, partitions or thresholds changed.")
    else:
        if REPORT.exists() or (MANIFESTS / "india-v3-test-inputs.json").exists():
            raise ValueError("Missing original evaluation freeze")
        write(LOCK, record)
    return record


def summary(tp: int, fp: int, fn: int) -> dict[str, Any]:
    def ratio(a: int, b: int) -> float | None:
        return a / b if b else None

    return dict(
        tp=tp,
        fp=fp,
        fn=fn,
        water_iou=ratio(tp, tp + fp + fn),
        f1=ratio(2 * tp, 2 * tp + fp + fn),
        precision=ratio(tp, tp + fp),
        recall=ratio(tp, tp + fn),
    )


def main() -> None:
    record = freeze()
    if REPORT.exists():
        previous = json.loads(REPORT.read_bytes())
        if previous["freeze_sha256"] != checksum(LOCK) or previous["inputs_sha256"] != checksum(
            MANIFESTS / "india-v3-test-inputs.json"
        ):
            raise ValueError("Evaluation record mismatch")
        print(json.dumps(previous["pooled"], indent=2))
        return
    print("Frozen", record["primary"], checksum(LOCK), flush=True)
    fetch(test=True)
    results: dict[str, dict[str, Any]] = {}
    names = ["local-vh-otsu", "baseline", *record["models"]]
    for item in samples("test"):
        raw = item.raw
        valid = np.isfinite(raw).all(axis=0)
        vh = raw[1]
        cutoff = otsu(vh[valid])
        masks = {"local-vh-otsu": vh < cutoff, "baseline": score(raw) <= record["baseline_db"]}
        for name, spec in record["models"].items():
            p = infer(name, "sigma0", raw, lambda _: None)
            if not np.array_equal(valid, np.isfinite(p)):
                raise ValueError("Incorrect radar coverage")
            masks[name] = p >= spec["threshold"]
        keep = valid & (item.label >= 0)
        truth = item.label[keep] == 1
        reports = {}
        for name in names:
            wet = masks[name][keep]
            reports[name] = summary(
                int((wet & truth).sum()), int((wet & ~truth).sum()), int((~wet & truth).sum())
            )
        results[item.tile] = dict(
            labelled=len(truth), water=int(truth.sum()), otsu_db=cutoff, results=reports
        )
        print("Scored", item.tile, flush=True)
    if list(results) != record["chips"] or freeze() != record:
        raise ValueError("Incomplete evaluation or changed checkpoints")
    pooled = {}
    for name in names:
        totals = [
            sum(s["results"][name][key] for s in results.values()) for key in ("tp", "fp", "fn")
        ]
        pooled[name] = summary(*totals)
    output = dict(
        freeze_sha256=checksum(LOCK),
        inputs_sha256=checksum(MANIFESTS / "india-v3-test-inputs.json"),
        primary=record["primary"],
        labelled=sum(s["labelled"] for s in results.values()),
        water=sum(s["water"] for s in results.values()),
        pooled=pooled,
        tiles=results,
    )
    write(REPORT, output)
    print(json.dumps(pooled, indent=2))


if __name__ == "__main__":
    main()
