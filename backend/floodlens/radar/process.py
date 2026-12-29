"""Prepare and publish one immutable scene in the job worker."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from PIL import Image
from pydantic import BaseModel, model_validator
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window

from ..db import BENGAL, CUSTOM, STUDY_ID, connect, digest
from ..learning.registry import checked, infer
from ..models import Job, Study
from ..prepare import checksum
from .dual import window_score
from .grid import Grid, aligned, grid
from .profile import (
    ASSETS,
    GEO,
    MANIFESTS,
    METRIC,
    PLAN,
    RAW,
    REGION_LABELS,
    RTC,
    WARNING,
    Bounds,
    Header,
    InvalidScene,
    Region,
    approved,
    inspect,
    local_env,
    region_bounds,
    region_inside,
)

MASKS = {
    "valid": "1 radar available, 0 missing",
    "reference": "0 missing, JRC 1 non-water, 2 seasonal, 3 permanent, prior radar 4 non-water, 5 water",
    "origin": "Reference source: 0 missing, 11-21 JRC year minus 2000, 100 prior radar consensus",
    "water": "1 predicted water from filtered VV/VH, 0 other radar",
    "new_water": "1 predicted water outside permanent or prior radar water, 0 other assessed cells",
    "unknown": "1 missing radar or reference, 0 assessed",
}
BASELINE = json.loads((MANIFESTS / "vh-baseline.json").read_bytes())
DUAL = json.loads((MANIFESTS / "dual-baseline.json").read_bytes())
HOSPITAL = (
    json.loads((MANIFESTS / "bengal-routing.json").read_bytes())["hospital"]
    if BENGAL
    else [92.689441, 26.344804]
)
REFERENCE_FILE = "bengal-reference.json" if BENGAL else "assam-reference.json"
REFERENCES = json.loads((MANIFESTS / REFERENCE_FILE).read_bytes())["products"]
if CUSTOM:
    HOSPITAL = CUSTOM["hospital"]
    REFERENCES = CUSTOM["masks"]
for product in REFERENCES:
    ASSETS[Path(product["path"]).name] = product


def configuration(header: Header) -> tuple[dict[str, Any], str]:
    year = header.acquired.year
    rtc = header.tile in RTC
    model = DUAL["gamma0" if rtc else "sigma0"]
    if CUSTOM:
        return model, "prior.tif"
    if BENGAL:
        item = REFERENCES[0]
        if rtc and item["model"] == model and max(item["priors"]) < header.acquired.isoformat():
            return model, Path(item["path"]).name
        return model, ""
    for prior in [True, False] if rtc else [False]:
        name = f"Assam_{year}" + ("_prior" if prior else "") + ".tif"
        if (RAW / "phase51" / name).is_file():
            item = ASSETS[name]
            if (
                item["year"] != year
                or any(y >= year for y in item["years"])
                or (
                    prior
                    and (
                        item["model"] != model
                        or len(item["priors"]) != 2
                        or max(item["priors"]) >= header.acquired.isoformat()
                    )
                )
            ):
                raise InvalidScene("bad_reference", "Pre-event reference mismatch.", "source", 409)
            return model, name
    if year == 2016 and (RAW / PLAN["reference"]).is_file():
        return model, PLAN["reference"]
    return model, ""


def input_digest(version: str, header: Header, uid: str) -> str:
    model, name = configuration(header)
    trained = checked(header.predictor)[1] if header.predictor != "baseline" else None
    return digest(
        version
        + header.model_dump_json()
        + json.dumps([model, ASSETS.get(name), BASELINE, trained], sort_keys=True)
        + uid
    )


class Artifact(BaseModel):
    name: str
    bytes: int
    sha256: str
    description: str


class Report(BaseModel):
    scene_id: str
    study_version: str
    graph_sha256: str
    header: Header
    grid: Grid
    bounds: Bounds
    region: Region = "full"
    region_label: str = REGION_LABELS["full"]
    region_bounds: Bounds | None = None
    overlap: str
    study_cells: int
    radar_cells: int
    assessed_cells: int
    water_cells: int
    new_water_cells: int
    unknown_cells: int
    labelled_cells: int
    water_iou: float | None
    model_id: str
    threshold_db: float | None
    probability_threshold: float | None = None
    checkpoint_sha256: str | None = None
    preprocessing: str | None = None
    direction: str
    reference_sha256: str | None
    label_sha256: str | None
    reference_source: str
    reference_rights: str
    reference_year: int
    reference_years: list[int] = []
    prior_dates: list[str] = []
    prior_cells: int = 0
    hospital_radar: bool | None = None
    hospital_reference: bool | None = None
    original_iou: float | None = None
    reference_bytes: int | None
    label_source: str | None
    label_bytes: int | None
    baseline_sha256: str
    artifacts: list[Artifact]
    warnings: list[str]
    warning: str = WARNING

    @model_validator(mode="after")
    def reference_provenance(self) -> "Report":
        # Older manifests used the annual JRC year even for a same-year radar pair.
        if (
            BENGAL
            and self.study_version == STUDY_ID
            and self.reference_sha256 == REFERENCES[0]["sha256"]
            and self.prior_dates == REFERENCES[0]["priors"]
        ):
            self.reference_year = int(self.prior_dates[-1][:4])
            self.reference_years = [self.reference_year]
            self.reference_source = "Sentinel-1 RTC consensus, " + " and ".join(self.prior_dates)
            self.reference_rights = (
                "Contains modified Copernicus Sentinel data via Microsoft Planetary Computer"
            )
        return self


def prepare_source(path: Path, temp: Path, progress: Callable[[int], None]) -> None:
    # Collapse band-specific masks into one validity footprint before interpolation.
    with (
        rasterio.open(path, driver="GTiff") as src,
        rasterio.open(
            temp,
            "w",
            driver="GTiff",
            transform=src.transform,
            crs=src.crs,
            count=2,
            dtype="float32",
            width=src.width,
            height=src.height,
            tiled=True,
            blockxsize=256,
            blockysize=256,
            nodata=np.nan,
        ) as dest,
    ):
        for y in range(0, src.height, 256):
            for x in range(0, src.width, 256):
                win = Window(x, y, min(256, src.width - x), min(256, src.height - y))
                data = np.ma.filled(src.read(window=win, masked=True), np.nan)
                valid = np.isfinite(data).all(axis=0)
                data[:, ~valid] = np.nan
                dest.write(data, window=win)
            if y % 2048 == 0:
                progress(15 + int(20 * y / src.height))


def preview(classes: Any, target: Grid, bounds: Bounds, path: Path) -> None:
    # Web Mercator bounds match a Leaflet image overlay. Transparent outside valid radar.
    extent = transform_bounds(GEO, "EPSG:3857", *bounds)
    width = 900
    height = round(width * (extent[3] - extent[1]) / (extent[2] - extent[0]))
    dst = np.zeros((height, width), dtype="uint8")
    reproject(
        classes,
        dst,
        src_transform=target.affine,
        src_crs=target.crs,
        dst_transform=from_bounds(*extent, width, height),
        dst_crs="EPSG:3857",
        resampling=Resampling.nearest,
    )
    palette = np.array(
        [
            [0, 0, 0, 0],
            [143, 133, 167, 181],
            [210, 224, 201, 195],
            [20, 91, 165, 235],
            [0, 161, 164, 236],
            [255, 175, 46, 235],
        ],
        dtype="uint8",
    )
    Image.fromarray(palette[dst]).save(path)


def masks(
    data: Any,
    ref: Any,
    inside: Any,
    threshold: float,
    signal: Any = None,
    *,
    probability: bool = False,
) -> tuple[dict[str, Any], Any]:
    valid = inside & np.isfinite(data).all(axis=0)
    data[:, ~valid] = np.nan
    ref = np.where(inside, ref, 255)
    known = valid & np.isin(ref, [1, 2, 3, 4, 5])
    usual = np.isin(ref, [3, 5])
    water = valid & (
        (signal >= threshold)
        if probability
        else ((data[1] if signal is None else signal) <= threshold)
    )
    possible = known & water & ~usual
    values = {
        "valid": np.where(inside, valid, 255),
        "reference": ref,
        "water": np.where(valid, water, 255),
        "new_water": np.where(known, possible, 255),
        "unknown": np.where(inside, ~known, 255),
    }
    display = np.select([possible, known & usual, known, water, valid], [4, 3, 2, 5, 1], default=0)
    return values, display


def process(
    source: Path,
    out: Path,
    scene_id: str,
    study: Study,
    header: Header,
    progress: Callable[[int], None],
) -> Report:
    geo = study.geography
    if (
        not geo
        or geo.crs != METRIC
        or (not CUSTOM and geo.country != "India")
        or study.id != STUDY_ID
    ):
        raise InvalidScene("wrong_study", "The configured study is required.", "study")
    if inspect(source, header.acquired, geo.bounds) != header.model_copy(
        update={"predictor": "baseline", "decision_policy": None, "region": "full"}
    ):
        raise InvalidScene("source_changed", "Source verification failed.")
    target = grid(geo.bounds)
    model, reference = configuration(header)
    threshold = float(model["threshold_db"])
    trained = header.predictor != "baseline"
    profile = "gamma0" if header.tile in RTC else "sigma0"
    checkpoint = None
    preprocessing = None
    if trained:
        _, run = checked(header.predictor)
        spec = run["models"][header.predictor]
        checkpoint = spec["sha256"]
        preprocessing = run["config"]["preprocessing"]
        if header.decision_policy != run["operating_policy"]:
            raise InvalidScene(
                "model_unavailable", "Model threshold version changed.", "predictor", 409
            )
        threshold = spec["calibration"][profile]["threshold"]
    warnings = []
    ref_info = ASSETS.get(reference, {})
    priors = ref_info.get("priors", [])
    matched = header.tile == "Nagaon_20160812"
    label = "India_285297_LabelHand.tif" if matched else f"{header.tile}_LabelHand.tif"
    ref_file = approved(reference) if reference else None
    label_file = (
        approved(label)
        if (matched or header.split == "train") and (RAW / label).is_file()
        else None
    )
    if CUSTOM:
        label = "comparison.tif"
        label_file = approved(label) if label in ASSETS else None
        if label_file:
            warnings.append(
                "IoU measures agreement with the uploaded mask. Independent accuracy is unverified."
            )
    if not ref_file:
        warnings.append(
            "Pre-event observations are unavailable. All change classifications are unknown."
        )
    if priors:
        warnings.append(
            "Two earlier radar estimates supply reference data where they agree. Seasonal changes can resemble flooding."
        )
    if header.acquired.year != 2016:
        warnings.append(
            "The detector was calibrated on 2016 imagery. Accuracy for this year is unverified."
        )
    descriptors = {**MASKS, "radar": "VV and VH in dB, bilinear, NaN where invalid"}
    if CUSTOM:
        descriptors["reference"] = "Uploaded reference. 0 unknown, 4 dry, 5 prior water"
        descriptors["origin"] = "101 uploaded reference, 0 missing"
    if trained:
        descriptors["probability"] = "Model water probability, NaN outside valid radar"
        descriptors["water"] = (
            "1 predicted water at or above the frozen probability threshold, 0 other radar"
        )
        warnings.append(
            "Experimental model trained on one Assam event. Water scores do not establish flood depth or road safety."
        )
    if label_file:
        descriptors["labels"] = "Nearest comparison labels, 1 water, 0 non-water, 255 ignored"
    temp = out / "source.tif"
    footprint = np.zeros((target.height, target.width), dtype="uint8")
    total = valid_count = known = predicted = new = labelled = inter = union = 0
    prior_count = old_inter = old_union = 0
    hospital_valid: bool | None = None
    hospital_known: bool | None = None
    convert = Transformer.from_crs(target.crs, GEO, always_xy=True)
    # Hospital position in the pinned OSM extract. No access inference.
    hcol = hrow = -1.0
    if HOSPITAL:
        hx, hy = Transformer.from_crs(GEO, target.crs, always_xy=True).transform(*HOSPITAL)
        hcol, hrow = ~target.affine @ (hx, hy)
    area_bounds = region_bounds(geo.bounds, header.region)
    with local_env(), ExitStack() as stack:
        prepare_source(source, temp, progress)

        def warp(file: Path, kind: str) -> Any:
            src = stack.enter_context(rasterio.open(file, driver="GTiff"))
            return stack.enter_context(aligned(src, target, kind))

        radar = warp(temp, "radar")
        probabilities = None
        if trained:
            progress(36)
            # Only the fixed, bounded study grid enters the model. No labels or reference.
            probabilities = infer(
                header.predictor, profile, radar.read(), lambda f: progress(36 + int(24 * f))
            )
        ref = warp(ref_file, "reference") if ref_file else None
        labels = warp(label_file, "label") if label_file else None
        writers: dict[str, Any] = {}
        for key in descriptors:
            continuous = key in ("radar", "probability")
            ds = stack.enter_context(
                rasterio.open(
                    out / (key + ".tif"),
                    "w",
                    driver="GTiff",
                    **target.options(),
                    dtype="float32" if continuous else "uint8",
                    count=2 if key == "radar" else 1,
                    nodata=np.nan if continuous else 255,
                    tiled=True,
                    blockxsize=256,
                    blockysize=256,
                    compress="deflate",
                )
            )
            ds.update_tags(
                study=study.id,
                scene=scene_id,
                warning=WARNING,
                description=descriptors[key],
                acquired=header.acquired.isoformat(),
                detector=header.predictor if trained else model["id"],
            )
            if key == "radar":
                ds.descriptions = ("VV", "VH")
                ds.units = ("dB", "dB")
            writers[key] = ds
        for win in target.windows():
            if win.col_off == 0:
                progress(60 + int(25 * win.row_off / target.height))
            data = radar.read(window=win)
            y, x = np.indices(data.shape[1:])
            eastings, northings = target.affine @ (x + win.col_off + 0.5, y + win.row_off + 0.5)
            lon, lat = convert.transform(eastings, northings)
            inside = region_inside(lon, lat, geo.bounds, header.region)
            classes = ref.read(1, window=win) if ref else np.zeros(inside.shape, dtype="uint8")
            origin = (
                ref.read(2, window=win) if ref and ref.count == 2 else np.where(classes > 0, 15, 0)
            )
            signal = (
                probabilities[win.toslices()]
                if probabilities is not None
                else window_score(radar, win)
            )
            values, display = masks(data, classes, inside, threshold, signal, probability=trained)
            if trained:
                writers["probability"].write(
                    np.where(values["valid"] == 1, signal, np.nan), 1, window=win
                )
            values["origin"] = np.where(inside, origin, 255)
            prior_count += int(((origin == 100) & (values["unknown"] == 0)).sum())
            row, col = int(hrow - win.row_off), int(hcol - win.col_off)
            if (
                win.row_off <= hrow < win.row_off + win.height
                and win.col_off <= hcol < win.col_off + win.width
                and inside[row, col]
            ):
                hospital_valid = bool(values["valid"][row, col] == 1)
                hospital_known = bool(values["unknown"][row, col] == 0)
            footprint[win.toslices()] = display
            total += int(inside.sum())
            valid_count += int((values["valid"] == 1).sum())
            known += int((values["unknown"] == 0).sum())
            predicted += int((values["water"] == 1).sum())
            new += int((values["new_water"] == 1).sum())
            if labels:
                truth = labels.read(1, window=win)
                available = inside & np.isin(truth, [0, 1])
                values["labels"] = np.where(available, truth, 255)
                usable = available & (values["valid"] == 1)
                wet = values["water"] == 1
                labelled += int(usable.sum())
                inter += int((usable & wet & (truth == 1)).sum())
                union += int((usable & (wet | (truth == 1))).sum())
                if header.split == "train":
                    old_wet = data[1] <= BASELINE["threshold_db"]
                    old_inter += int((usable & old_wet & (truth == 1)).sum())
                    old_union += int((usable & (old_wet | (truth == 1))).sum())
            writers["radar"].write(data, window=win)
            for key, array in values.items():
                writers[key].write(array.astype("uint8"), 1, window=win)
    temp.unlink()
    if not valid_count:
        raise InvalidScene(
            "no_valid_pixels",
            "No valid VV/VH cells overlap the selected area."
            if header.region != "full"
            else "No valid VV/VH cells overlap the study.",
        )
    if valid_count < total:
        warnings.append("Partial radar coverage. Unobserved areas remain unknown.")
    if known < valid_count:
        warnings.append(
            "Some radar cells lack a pre-event reference. Water change is unknown there."
        )
    if not labelled:
        warnings.append("No overlapping labels. Accuracy metrics are unavailable.")
    progress(90)
    preview(footprint, target, geo.bounds, out / "preview.png")
    files = {k + ".tif": v for k, v in descriptors.items()}
    files["preview.png"] = "EPSG:3857 display only. Transparent outside valid radar."
    report = Report(
        scene_id=scene_id,
        study_version=study.id,
        graph_sha256=geo.graph_sha256,
        header=header,
        grid=target,
        bounds=geo.bounds,
        region=header.region,
        region_label=REGION_LABELS[header.region],
        region_bounds=area_bounds,
        overlap="partial" if valid_count < total else "full",
        study_cells=total,
        radar_cells=valid_count,
        assessed_cells=known,
        water_cells=predicted,
        new_water_cells=new,
        unknown_cells=total - known,
        labelled_cells=labelled,
        water_iou=inter / union if union else None,
        original_iou=old_inter / old_union if old_union else None,
        model_id=header.predictor if trained else model["id"],
        threshold_db=None if trained else threshold,
        probability_threshold=threshold if trained else None,
        checkpoint_sha256=checkpoint,
        preprocessing=preprocessing,
        direction=">=" if trained else model["direction"],
        reference_sha256=checksum(ref_file) if ref_file else None,
        label_sha256=checksum(label_file) if label_file else None,
        reference_source=ref_info.get("source", "Unavailable"),
        reference_rights=ref_info.get("rights", "Unavailable"),
        reference_year=header.acquired.year if BENGAL or CUSTOM else header.acquired.year - 1,
        reference_years=ref_info.get("years", [2015] if ref_file else []),
        prior_dates=priors,
        prior_cells=prior_count,
        hospital_radar=hospital_valid,
        hospital_reference=hospital_known,
        reference_bytes=ref_file.stat().st_size if ref_file else None,
        label_source=ASSETS[label]["source"] if label_file else None,
        label_bytes=label_file.stat().st_size if label_file else None,
        baseline_sha256=digest(json.dumps(model, sort_keys=True)),
        artifacts=[
            Artifact(
                name=name,
                bytes=(out / name).stat().st_size,
                sha256=checksum(out / name),
                description=desc,
            )
            for name, desc in files.items()
        ],
        warnings=warnings,
    )
    (out / "manifest.json").write_bytes(report.model_dump_json(indent=2).encode())
    return report


def execute(path: Path, job: Job, progress: Callable[[int], None]) -> Report:
    with connect(path) as conn:
        row = conn.execute(
            """SELECT s.header,s.study_digest,t.payload,t.digest,j.input_digest FROM scenes s
            JOIN jobs j ON j.id=s.id
            JOIN india_studies t ON t.id=s.study_id WHERE s.id=?""",
            (job.id,),
        ).fetchone()
    if not row or row["study_digest"] != row["digest"]:
        raise InvalidScene("study_changed", "Study version changed. Import the scene again.")
    header = Header.model_validate_json(row["header"])
    if row["input_digest"] != input_digest(row["digest"], header, job.id):
        raise InvalidScene("profile_changed", "Scene or baseline changed. Import the scene again.")
    folder = path.parent / "scenes" / job.id
    dest = folder / str(job.attempt)
    dest.mkdir()
    return process(
        folder / "input.tif",
        dest,
        job.id,
        Study.model_validate_json(row["payload"]),
        header,
        progress,
    )
