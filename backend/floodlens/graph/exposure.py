"""Measure physical road lengths on the immutable metric change grid."""

from __future__ import annotations

import json
from math import floor, hypot
from pathlib import Path
from typing import Any, Literal

import numpy as np
import rasterio
from pydantic import BaseModel
from pyproj import Transformer
from shapely import STRtree, box, linestrings

from ..db import connect, digest
from ..prepare import checksum
from ..radar.api import published
from ..radar.grid import Grid, grid
from ..radar.profile import (
    GEO,
    REGION_LABELS,
    Bounds,
    InvalidScene,
    Region,
    local_env,
    region_inside,
)
from .adapter import STUDY, Snapshot, load
from .routing import Network, Point

POLICY = (
    "custom-impact-v1"
    if STUDY.startswith("custom-")
    else "canning-impact-v1"
    if STUDY == "canning-v1"
    else "nagaon-impact-v1"
)
MIN_COVERAGE = 0.8
DEFAULT_EXPOSURE = 20


class Lengths(BaseModel):
    total_m: float
    assessed_m: float
    exposed_m: float
    crossing: str | None
    region_m: float | None = None


class Facility(BaseModel):
    id: str
    name: str
    state: Literal["possible", "unknown", "unflagged", "outside"]


class Measurements(BaseModel):
    roads: dict[str, Lengths]
    facilities: list[Facility]
    possible_km2: float
    unknown_km2: float


class RoadExposure(Lengths):
    coverage: float
    exposure: float | None
    state: Literal["flagged", "unknown", "review", "unflagged", "outside"]


class Impact(BaseModel):
    scene_id: str
    measurement_id: str
    policy: str
    min_coverage: float
    exposure_pct: int
    region: Region = "full"
    region_label: str = REGION_LABELS["full"]
    region_bounds: Bounds | None = None
    roads: dict[str, RoadExposure]
    possible_km2: float
    unknown_km2: float
    flagged_km: float
    exposed_km: float
    assessed_km: float
    unknown_km: float
    flagged_segments: int
    threshold_changes: list[str]
    unknown_segments: int
    review_segments: int
    outside_segments: int = 0
    facilities: list[Facility]
    possible_facilities: int
    unknown_facilities: int
    outside_facilities: int = 0


def measure(
    line: list[Point],
    mask: Any,
    step: float,
    crossing: str | None,
    intersects: bool = True,
    region_grid: Any = None,
) -> Lengths:
    """Split at every pixel edge. Coordinates are in grid units, expressed as (col,row)."""
    total = assessed = exposed = in_area = 0.0
    height, width = mask.shape
    for (x, y), (end_x, end_y) in zip(line, line[1:]):
        dx, dy = end_x - x, end_y - y
        length = hypot(dx, dy) * step
        total += length
        if not length or (not intersects and region_grid is None):
            continue
        cuts = {0.0, 1.0}
        for start, stop, delta, limit in ((x, end_x, dx, width), (y, end_y, dy, height)):
            if delta:
                lo = max(0, floor(min(start, stop)) + 1)
                hi = min(limit, floor(max(start, stop)))
                cuts.update((i - start) / delta for i in range(lo, hi + 1))
        ordered = sorted(cuts)
        for a, b in zip(ordered, ordered[1:]):
            t = (a + b) / 2
            col, row = floor(x + dx * t), floor(y + dy * t)
            if 0 <= row < height and 0 <= col < width:
                if region_grid is not None and not region_grid[row, col]:
                    continue
                part = (b - a) * length
                if region_grid is not None:
                    in_area += part
                value = mask[row, col]
                if value in (0, 1):
                    assessed += part
                    if value == 1:
                        exposed += part
    if total <= 0:
        raise ValueError("Degenerate physical road")
    region_m = min(total, in_area) if region_grid is not None else total
    assessed = min(region_m, assessed)
    return Lengths(
        total_m=total,
        assessed_m=assessed,
        exposed_m=min(assessed, exposed),
        crossing=crossing,
        region_m=region_m,
    )


def analyse(
    net: Network,
    target: Grid,
    mask: Any,
    facilities: list[dict[str, Any]],
    unknown_cells: int,
    *,
    region: Region = "full",
    study_bounds: Bounds | None = None,
    structure_mask: Any = None,
) -> Measurements:
    project = Transformer.from_crs("EPSG:4326", target.crs, always_xy=True)
    inverse = ~target.affine

    def pixel(x: float, y: float) -> Point:
        px, py = inverse @ project.transform(x, y)
        return float(px), float(py)

    region_grid = None
    if region != "full" and study_bounds is not None:
        convert = Transformer.from_crs(target.crs, GEO, always_xy=True)
        ys, xs = np.indices((target.height, target.width))
        eastings = target.affine.c + (xs + 0.5) * target.affine.a
        northings = target.affine.f + (ys + 0.5) * target.affine.e
        lon, lat = convert.transform(eastings, northings)
        region_grid = region_inside(lon, lat, study_bounds, region)

    # Index only blocks with an observed change class. Grid traversal measures partial pixels.
    blocks = []
    for win in target.windows():
        if (mask[win.toslices()] != 255).any():
            x, y = win.col_off, win.row_off
            blocks.append(box(x, y, x + win.width, y + win.height))
    index = STRtree(blocks)
    arcs = list(net.roads.values())
    lines = [[pixel(*xy) for xy in arc.line] for arc in arcs]
    touched = {i for i, line in enumerate(lines) if len(index.query(linestrings(line)))}
    roads = {
        arc.segment: measure(
            lines[i],
            structure_mask
            if structure_mask is not None and (arc.group or arc.review in ("bridge", "tunnel"))
            else mask,
            target.resolution_m,
            arc.review or ("bridge" if arc.group else None),
            i in touched,
            region_grid,
        )
        for i, arc in enumerate(arcs)
    }
    points: dict[str, Facility] = {}
    for f in facilities:
        col, row = map(floor, pixel(*f["geometry"]["coordinates"]))
        in_bounds = 0 <= row < target.height and 0 <= col < target.width
        if region_grid is not None and (not in_bounds or not region_grid[row, col]):
            state: Literal["possible", "unknown", "unflagged", "outside"] = "outside"
        else:
            value = int(mask[row, col]) if in_bounds else 255
            state = "possible" if value == 1 else "unflagged" if value == 0 else "unknown"
        points[f["id"]] = Facility(
            id=f["id"],
            name=f["properties"]["name"],
            state=state,
        )
    area = target.resolution_m**2 / 1_000_000
    return Measurements(
        roads=roads,
        facilities=list(points.values()),
        possible_km2=int((mask == 1).sum()) * area,
        unknown_km2=unknown_cells * area,
    )


def meets_exposure(fraction: float | None, pct: int) -> bool:
    return fraction is not None and fraction + 1e-12 >= pct / 100


def classify(lengths: Lengths, exposure_pct: int, region: Region = "full") -> RoadExposure:
    denom = (
        lengths.region_m if region != "full" and lengths.region_m is not None else lengths.total_m
    )
    if region != "full" and denom <= 1e-8:
        return RoadExposure(**lengths.model_dump(), coverage=0.0, exposure=None, state="outside")
    coverage = min(1.0, lengths.assessed_m / denom) if denom > 0 else 0.0
    fraction = lengths.exposed_m / lengths.assessed_m if lengths.assessed_m else None
    row = RoadExposure(
        **lengths.model_dump(), coverage=coverage, exposure=fraction, state="unflagged"
    )
    if row.crossing and row.exposed_m > 1e-8:
        row.state = "review"
    elif coverage + 1e-12 < MIN_COVERAGE:
        row.state = "unknown"
    elif meets_exposure(fraction, exposure_pct):
        row.state = "flagged"
    return row


def summarize(
    scene: str,
    key: str,
    data: Measurements,
    pct: int,
    *,
    region: Region = "full",
    region_label: str = REGION_LABELS["full"],
    region_bounds: Bounds | None = None,
) -> Impact:
    roads = {s: classify(r, pct, region) for s, r in data.roads.items()}
    rows = list(roads.values())
    in_region = [r for r in rows if r.state != "outside"]
    return Impact(
        scene_id=scene,
        measurement_id=key,
        policy=POLICY,
        min_coverage=MIN_COVERAGE,
        exposure_pct=pct,
        region=region,
        region_label=region_label,
        region_bounds=region_bounds,
        roads=roads,
        possible_km2=data.possible_km2,
        unknown_km2=data.unknown_km2,
        flagged_km=sum(r.total_m for r in in_region if r.state == "flagged") / 1000,
        exposed_km=sum(r.exposed_m for r in in_region) / 1000,
        assessed_km=sum(r.assessed_m for r in in_region) / 1000,
        unknown_km=sum(
            max(
                0.0,
                (r.region_m if region != "full" and r.region_m is not None else r.total_m)
                - r.assessed_m,
            )
            for r in in_region
        )
        / 1000,
        flagged_segments=sum(r.state == "flagged" for r in in_region),
        threshold_changes=sorted(
            (
                key
                for key, road in roads.items()
                if road.state in ("flagged", "unflagged")
                and meets_exposure(road.exposure, 20) != meets_exposure(road.exposure, 40)
            ),
            key=lambda key: (-roads[key].exposed_m, key),
        ),
        unknown_segments=sum(r.coverage + 1e-12 < MIN_COVERAGE for r in in_region),
        review_segments=sum(r.state == "review" for r in in_region),
        outside_segments=sum(r.state == "outside" for r in rows),
        facilities=data.facilities,
        possible_facilities=sum(f.state == "possible" for f in data.facilities),
        unknown_facilities=sum(f.state == "unknown" for f in data.facilities),
        outside_facilities=sum(f.state == "outside" for f in data.facilities),
    )


def read_impact(db: Path, scene: str, pct: int) -> tuple[Snapshot, Impact]:
    report, folder = published(db, scene)
    snap = load(db, report.graph_sha256)
    geo = snap.study.geography
    target = report.grid
    if not geo or report.study_version != STUDY or target != grid(geo.bounds):
        raise ValueError("Stale study grid")
    path = folder / "new_water.tif"
    item = next((a for a in report.artifacts if a.name == path.name), None)
    if not item or not path.is_file() or checksum(path) != item.sha256:
        raise InvalidScene(
            "version_mismatch", "Change mask is missing or has changed.", "scene_id", 409
        )
    prefix = "grid-split-v1" if report.region == "full" else f"grid-split-v2:{report.region}"
    key = digest(prefix + scene + snap.fingerprint + item.sha256)
    with connect(db) as conn:
        row = conn.execute(
            "SELECT payload,digest FROM road_measurements WHERE id=?", (key,)
        ).fetchone()
    if row:
        if digest(row["payload"]) != row["digest"]:
            raise ValueError("Stale measurements")
        result = Measurements.model_validate_json(row["payload"])
    else:
        with local_env(), rasterio.open(path, driver="GTiff") as src:
            if (
                src.crs.to_string() != target.crs
                or src.transform != target.affine
                or src.shape != (target.height, target.width)
                or src.nodata != 255
                or src.count != 1
            ):
                raise ValueError("Incompatible change raster")
            mask = src.read(1)
        if (
            not np.isin(mask, [0, 1, 255]).all()
            or (mask == 1).sum() != report.new_water_cells
            or (mask != 255).sum() != report.assessed_cells
        ):
            raise ValueError("Inconsistent mask counts")
        hospitals = db.parent / "prepared" / STUDY / "hospitals.geojson"
        features = json.loads(hospitals.read_bytes())["features"]
        result = analyse(
            snap.network,
            target,
            mask,
            features,
            report.unknown_cells,
            region=report.region,
            study_bounds=geo.bounds,
        )
        payload = result.model_dump_json()
        with connect(db, write=True) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO road_measurements(id,scene_id,payload,digest) VALUES(?,?,?,?)",
                (key, scene, payload, digest(payload)),
            )
    return snap, summarize(
        scene,
        key,
        result,
        pct,
        region=report.region,
        region_label=report.region_label,
        region_bounds=report.region_bounds or report.bounds,
    )
