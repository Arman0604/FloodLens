"""Stress the frozen Nagaon detectors on the same saved radar grids."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any

import numpy as np
import rasterio

from ..db import BENGAL, CUSTOM, connect
from ..graph.adapter import CUT, DETOUR, GRAPH, POLICY, STUDY, Snapshot, load
from ..graph.exposure import MIN_COVERAGE, analyse, classify
from ..learning.registry import catalog, checked, infer
from ..prepare import checksum
from ..radar.api import published
from ..radar.dual import score
from ..radar.grid import Grid, grid
from ..radar.profile import RAW, WARNING, local_env
from .failures import access_states, witness
from .metrics import VARIANTS, States, compare, perturb, ratio, transitions, water

HOSTED_ASSAM = not BENGAL and not CUSTOM and not (RAW / "India_285297_S1Hand.tif").is_file()
AGREEMENT_MODE = BENGAL or HOSTED_ASSAM

TILES = (
    {"Canning_20200531": "gamma0", "Canning_20200525": "gamma0"}
    if BENGAL
    else {"Nagaon_20220618": "gamma0", "Nagaon_20160812": "gamma0"}
    if HOSTED_ASSAM
    else {"India_285297": "sigma0", "Nagaon_20160812": "gamma0"}
)
if CUSTOM:
    TILES = {CUSTOM["tile"]: "gamma0"}
RULES: dict[str, Any] = dict(
    version="custom-agreement-v1"
    if CUSTOM
    else "canning-agreement-v1"
    if BENGAL
    else "nagaon-agreement-v1"
    if HOSTED_ASSAM
    else "nagaon-stress-v1",
    graph=GRAPH,
    routing=POLICY,
    coverage=MIN_COVERAGE,
    exposure_pct=20,
    usual_water=[3, 5],
    crossings="unresolved",
    access="Include then exclude unknown roads. Disagreement is unknown.",
    masking="One contiguous rectangle covering about 10% of the valid radar bounding box",
    coarse="2x2 valid means in dB, nearest upsampling, preserve original missing centres",
    shift="One pixel east, invalid west edge, no wrapping",
    warning=WARNING,
)


@dataclass
class Scene:
    radar: Any
    reference: Any
    labels: Any
    grid: Grid
    source: dict[str, Any]


def sources(db: Path) -> dict[str, str]:
    ids = {}
    with connect(db) as conn:
        for tile in TILES:
            row = conn.execute(
                """SELECT s.id FROM scenes s JOIN jobs j ON s.id=j.id
                WHERE j.state='succeeded' AND s.study_id=? AND json_extract(s.header,'$.tile')=?
                AND coalesce(json_extract(s.header,'$.predictor'),'baseline')='baseline'
                AND coalesce(json_extract(s.header,'$.region'),'full')='full'
                ORDER BY s.rowid DESC LIMIT 1""",
                (STUDY, tile),
            ).fetchone()
            if row is None:
                raise ValueError(f"Run {tile} with the threshold baseline in Radar first.")
            ids[tile] = row["id"]
    return ids


def read(db: Path, snap: Snapshot, tile: str, uid: str) -> Scene:
    report, folder = published(db, uid)
    geo = snap.study.geography
    if (
        not geo
        or report.graph_sha256 != GRAPH
        or report.header.tile != tile
        or report.header.predictor != "baseline"
        or report.grid != grid(geo.bounds)
        or (not CUSTOM and not AGREEMENT_MODE and not report.labelled_cells)
        or report.threshold_db is None
    ):
        raise ValueError("Development scene or graph mismatch")
    hashes = {a.name: a.sha256 for a in report.artifacts}

    def array(name: str) -> Any:
        path = folder / name
        if checksum(path) != hashes[name]:
            raise ValueError("Saved artifact mismatch")
        with local_env(), rasterio.open(path, driver="GTiff") as src:
            if (
                src.crs.to_string() != report.grid.crs
                or src.transform != report.grid.affine
                or src.shape != (report.grid.height, report.grid.width)
            ):
                raise ValueError("Development grid mismatch")
            return src.read() if name == "radar.tif" else src.read(1)

    comparison_mask = "water.tif" if AGREEMENT_MODE or not report.labelled_cells else "labels.tif"
    raw, ref, labels = array("radar.tif"), array("reference.tif"), array(comparison_mask)
    return Scene(
        raw,
        ref,
        labels,
        report.grid,
        dict(
            scene_id=uid,
            tile=tile,
            event=report.header.acquired.isoformat(),
            profile=TILES[tile],
            baseline_db=report.threshold_db,
            assets={k: hashes[k] for k in ("radar.tif", "reference.tif", comparison_mask)},
        ),
    )


def endpoints(snap: Snapshot) -> dict[str, tuple[str, str]]:
    return {
        a + " / " + b: (o.node, h.node)
        for a, o in snap.origins.items()
        for b, h in snap.hospitals.items()
        if o.node and h.node
    }


@dataclass
class Outcome:
    roads: States
    pairs: States
    boundary: list[str]


def downstream(snap: Snapshot, scene: Scene, wet: Any, valid: Any) -> Outcome:
    known = valid & np.isin(scene.reference, [1, 2, 3, 4, 5])
    change = np.where(known, wet & ~np.isin(scene.reference, RULES["usual_water"]), 255).astype(
        "uint8"
    )
    data = analyse(snap.network, scene.grid, change, [], int((~known).sum()))
    roads: States = {}
    for unit, length in data.roads.items():
        row = classify(length, RULES["exposure_pct"])
        roads[unit] = None if row.crossing or row.state == "unknown" else row.state == "flagged"
    states, boundary = access_states(snap.network, roads, endpoints(snap))
    return Outcome(roads, states, boundary)


def model_specs(profile: str, baseline: float) -> dict[str, Any]:
    specs = {"baseline": dict(sha256=None, threshold=baseline)}
    for model in catalog()[1:]:
        _, info = checked(model.id)
        spec = info["models"][model.id]
        specs[model.id] = dict(
            sha256=spec["sha256"], threshold=spec["calibration"][profile]["threshold"]
        )
    return specs


def predict(
    raw: Any, profile: str, name: str, spec: dict[str, Any], tick: Callable[[], None]
) -> Any:
    if name == "baseline":
        return score(raw) <= spec["threshold"]
    if checked(name)[1]["models"][name]["sha256"] != spec["sha256"]:
        raise ValueError("Model changed during experiment")
    return infer(name, profile, raw, lambda _: tick()) >= spec["threshold"]


def describe(
    scene: Scene, ref: Outcome, base: Outcome, now: Outcome, clean: Any, wet: Any, valid: Any
) -> dict[str, Any]:
    support = np.isfinite(scene.radar).all(axis=0) & np.isin(scene.labels, [0, 1])
    shared = support & valid
    result: dict[str, Any] = dict(
        water=water(wet, scene.labels, shared),
        cells=int(support.sum()),
        excluded=int((support & ~valid).sum()),
        excluded_share=ratio(int((support & ~valid).sum()), int(support.sum())),
        boundary_pairs=now.boundary,
        pair_states=now.pairs,
        water_digest=sha256(np.stack((wet, valid)).tobytes()).hexdigest(),
    )
    clean_metrics = water(clean, scene.labels, shared)
    result["clean_common"] = {"water": clean_metrics}
    result["common"] = {"water": result["water"]}
    for key in ("roads", "pairs"):
        target, before, after = getattr(ref, key), getattr(base, key), getattr(now, key)
        common = {k for k in target if before[k] is not None and after[k] is not None}
        result[key] = compare(target, after)
        result["common"][key] = compare(target, after, common)
        result["clean_common"][key] = compare(target, before, common)
        result[key + "_changes"] = transitions(target, before, after)
    delta = {}
    for key, metrics in [
        ("water", ["iou", "precision", "recall"]),
        ("roads", ["f1"]),
        ("pairs", ["false_rate", "missed_rate"]),
    ]:
        for m in metrics:
            a, b = result["clean_common"][key][m], result["common"][key][m]
            delta[key + "_" + m] = b - a if a is not None and b is not None else None
    result["delta"] = delta
    return result


def synthetic_control(snap: Snapshot) -> dict[str, Any]:
    for key, nodes in endpoints(snap).items():
        ref: States = {k: False for k in snap.network.roads}
        pred = {**ref, CUT: True, DETOUR: True}
        if BENGAL:
            pred = {a.segment: nodes[1] in (a.start, a.end) for a in snap.network.arcs}
        if (
            access_states(snap.network, ref, {key: nodes})[0][key]
            and access_states(snap.network, pred, {key: nodes})[0][key] is False
        ):
            return witness(snap.network, ref, pred, key, nodes, True, False, synthetic=True)
    raise ValueError("Synthetic control incompatible with network")


def run(
    db: Path, ids: dict[str, str], seed: int, progress: Callable[[int], None]
) -> dict[str, Any]:
    snap = load(db, GRAPH)
    pairs = endpoints(snap)
    failures = [] if CUSTOM else [synthetic_control(snap)]
    report: dict[str, Any] = dict(
        policy=RULES,
        study=snap.fingerprint,
        seed=seed,
        failures=failures,
        device="CPU",
        timing="Clean grid only. One warm-up, median of three passes, milliseconds. From aligned radar through inference, road measurement and routing.",
        origins=sum(bool(e.node) for e in snap.origins.values()),
        hospitals=sum(bool(e.node) for e in snap.hospitals.values()),
        excluded_endpoints={
            k: e.exclusion for k, e in {**snap.origins, **snap.hospitals}.items() if not e.node
        },
        roads=len(snap.network.roads),
        pairs=len(pairs),
        views=[],
        limitations=[
            "West Bengal has no independent hand labels here. Scores measure agreement with the clean VV/VH threshold mask, not accuracy.",
            "Models trained in Assam are applied without local calibration. Access is simulated.",
        ]
        if BENGAL
        else [
            "Independent hand labels are not bundled in this hosted deployment. Scores measure agreement with the clean VV/VH threshold mask on the 2016 and 2022 Nagaon RTC scans, not accuracy.",
            "Road and access references are simulations. Water agreement cannot establish travel safety or access accuracy.",
        ]
        if HOSTED_ASSAM
        else [
            "One 2016 Assam event, two views of one labelled area. No independent 2022 labels.",
            "The Phase 7 spatial test has already been evaluated. No untouched final event is available.",
            "Road and access references are simulations. Water IoU cannot establish travel safety or access accuracy.",
        ],
    )
    if CUSTOM:
        comparison = (
            "uploaded comparison mask" if len(CUSTOM["masks"]) > 1 else "clean threshold mask"
        )
        report["limitations"] = [
            f"Scores measure agreement with the {comparison}. Independent accuracy is unverified.",
            "Models trained in Assam are applied without local calibration. Access is simulated.",
        ]
    for v, (tile, profile) in enumerate(TILES.items()):
        scene = read(db, snap, tile, ids[tile])
        ref = downstream(snap, scene, scene.labels == 1, np.isin(scene.labels, [0, 1]))
        specs = model_specs(profile, scene.source["baseline_db"])
        view = dict(
            **scene.source,
            models=specs,
            reference_pairs=ref.pairs,
            reference_boundary=ref.boundary,
            results=[],
        )
        report["views"].append(view)
        baselines = {}
        for m, (name, spec) in enumerate(specs.items()):
            for j, kind in enumerate(VARIANTS):
                pct = 10 + int(86 * (v + (m + j / len(VARIANTS)) / len(specs)) / len(TILES))

                def tick(value: int = pct) -> None:
                    progress(value)

                tick()
                raw = perturb(scene.radar, kind, seed)
                valid = np.isfinite(raw).all(axis=0)
                times = []
                hosted_custom = bool(CUSTOM) and os.environ.get("FLOODLENS_INLINE_WORKER") == "1"
                trials = 1 if (kind != "clean" or hosted_custom) else 4
                for trial in range(trials):
                    tick()
                    start = perf_counter()
                    wet = predict(raw, profile, name, spec, tick)
                    split = perf_counter()
                    outcome = downstream(snap, scene, wet, valid)
                    end = perf_counter()
                    if trial or hosted_custom:
                        times.append(((split - start) * 1000, (end - start) * 1000))
                if kind == "clean":
                    clean, base = wet, outcome
                row = describe(scene, ref, base, outcome, clean, wet, valid)
                if times:
                    row.update(
                        inference_ms=median(a for a, _ in times),
                        pipeline_ms=median(b for _, b in times),
                        samples_ms=times,
                    )
                if name == "baseline":
                    baselines[kind] = outcome
                for key in ("roads", "pairs"):
                    row[key + "_vs_baseline"] = transitions(
                        getattr(ref, key), getattr(baselines[kind], key), getattr(outcome, key)
                    )
                for key in row["pairs"]["extra"] + row["pairs"]["missed"]:
                    case = witness(
                        snap.network,
                        ref.roads,
                        outcome.roads,
                        key,
                        pairs[key],
                        bool(ref.pairs[key]),
                        bool(outcome.pairs[key]),
                    )
                    failures.append(dict(**case, tile=tile, model=name, variant=kind))
                view["results"].append(dict(model=name, variant=kind, **row))
                print(
                    tile,
                    name,
                    kind,
                    round(row["water"]["iou"] or 0, 4),
                    row["roads"]["total"],
                    row["pairs"]["total"],
                    flush=True,
                )
    return report
