"""Re-score completed Phase 7 development runs on identical labelled cells."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import rasterio

from ..db import DB, connect
from ..radar.api import published
from ..radar.process import Report
from ..radar.profile import MANIFESTS
from .registry import catalog, checked


def otsu(vh: Any) -> float:
    # One histogram per scene, before applying the hand label mask.
    counts, edges = np.histogram(vh, bins=256)
    centers = (edges[:-1] + edges[1:]) / 2
    weight = counts.cumsum()[:-1] / len(vh)
    moment = (counts * centers).cumsum() / len(vh)
    valid = (weight > 0) & (weight < 1)
    if not valid.any():
        raise ValueError("Cannot separate constant backscatter")
    score = np.full(weight.shape, -np.inf)
    score[valid] = (moment[-1] * weight[valid] - moment[:-1][valid]) ** 2 / (
        weight[valid] * (1 - weight[valid])
    )
    return float(edges[np.argmax(score) + 1])


def metrics(wet: Any, truth: Any) -> dict[str, Any]:
    tp = int((wet & truth).sum())
    fp = int((wet & ~truth).sum())
    fn = int((~wet & truth).sum())
    return dict(tp=tp, fp=fp, fn=fn, water_iou=tp / (tp + fp + fn), f1=2 * tp / (2 * tp + fp + fn))


def runs(tile: str) -> dict[str, tuple[Report, Path]]:
    results = {}
    with connect(DB) as conn:
        rows = conn.execute(
            """SELECT s.id FROM scenes s JOIN jobs j ON j.id=s.id
            WHERE s.study_id='nagaon-v1' AND j.state='succeeded'
            AND json_extract(s.header,'$.tile')=? ORDER BY s.rowid DESC""",
            (tile,),
        ).fetchall()
    for row in rows:
        r, folder = published(DB, row["id"])
        name = r.header.predictor
        if name in results:
            continue
        if name != "baseline":
            _, info = checked(name)
            model = info["models"][name]
            profile = "sigma0" if tile == "India_285297" else "gamma0"
            if (
                r.header.decision_policy != info["operating_policy"]
                or model["sha256"] != r.checkpoint_sha256
                or r.probability_threshold != model["calibration"][profile]["threshold"]
            ):
                continue
        results[name] = (r, folder)
    missing = {det.id for det in catalog()} - results.keys()
    if missing:
        raise ValueError(f"Run {tile} with {sorted(missing)} in Radar first.")
    return results


def compare(tile: str) -> dict[str, Any]:
    scenes = runs(tile)
    base, path = scenes["baseline"]
    with rasterio.open(path / "radar.tif") as src:
        grid = (src.crs, src.transform, src.shape)
        vh = src.read(2)
    valid = np.isfinite(vh)
    cutoff = otsu(vh[valid])

    def read(file: Path) -> Any:
        with rasterio.open(file) as src:
            if grid != (src.crs, src.transform, src.shape):
                raise ValueError("Grid mismatch")
            return src.read(1)

    labels = read(path / "labels.tif")
    mask = valid & np.isin(labels, [0, 1])
    truth = labels[mask] == 1
    scores = {"local-vh-otsu": dict(threshold_db=cutoff, **metrics(vh[mask] < cutoff, truth))}
    for name, (report, folder) in sorted(scenes.items()):
        water = read(folder / "water.tif")
        if (
            report.header.sha256 != base.header.sha256
            or not np.array_equal(labels, read(folder / "labels.tif"))
            or not np.array_equal(valid, np.isin(water, [0, 1]))
        ):
            raise ValueError("Different input or coverage")
        score = metrics(water[mask] == 1, truth)
        if score["water_iou"] != report.water_iou or len(truth) != report.labelled_cells:
            raise ValueError("Published score mismatch")
        scores[name] = dict(model=report.model_id, checkpoint=report.checkpoint_sha256, **score)
    return dict(
        source_sha256=base.header.sha256,
        labelled_cells=len(truth),
        water_cells=int(truth.sum()),
        results=scores,
    )


def main() -> None:
    report = {tile: compare(tile) for tile in ("India_285297", "Nagaon_20160812")}
    output = json.dumps(report, indent=2, allow_nan=False)
    (MANIFESTS / "india-v3-development.json").write_text(
        output + "\n", encoding="utf8", newline="\n"
    )
    print(output)


if __name__ == "__main__":
    main()
