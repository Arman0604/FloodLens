"""Bind Phase 2 geometry, graph and snap metadata to versioned scenario inputs."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import networkx as nx
from pydantic import BaseModel
from shapely import STRtree
from shapely.geometry import LineString, shape

from ..db import BENGAL, CUSTOM, STUDY_ID, connect, digest
from ..models import Study
from ..prepare import checksum
from ..radar.profile import MANIFESTS, Bounds, Region, region_inside
from .routing import Arc, Closures, Evidence, Network, Point

STUDY = STUDY_ID
GRAPH = "ce9d6e21dfbceb0b83b85e3937039f951bd9170f3f4d3f872cf27926a7948ca6"
POLICY = "strict-segment-v1"
DETOUR = "w219019167.17.1133672850-1133672924"
CUT = "w1082320811.0.9919169682-9919169683"


# One distinct, linked road node per place in the interactive planner (2 NW + 3 NE + 3 SW + 3 SE, plus 1 NW hospital = 12 total).
PLACES = ("n11132408209", "n11132360218")

# Additional real mapped OSM POIs and main-component road junctions in Q2 (NE), Q3 (SW), Q4 (SE)
# so every quadrant holds at least three linked places without altering the immutable graph checksum.
EXTRA_PLACES: tuple[tuple[str, str, str, float | None, float | None, float], ...] = (
    # NE (Q2)
    ("n7153255040", "Mini PHC, Karaiyani", "12830311446", 92.7386421, 26.3586648, 30.3),
    ("n9659096653", "Chakarigaon Bypass", "567377640", 92.7271085, 26.3424303, 43.6),
    ("n12830488031", "Nagaon Bypass East", "12830488031", None, None, 0.0),
    # SW (Q3)
    ("n13196973601", "NH27 · Anurag Point", "5792961886", 92.703212, 26.3084687, 30.9),
    ("n13426357745", "SW Central Junction", "13426357745", None, None, 0.0),
    ("n13426357712", "SW South-West Junction", "13426357712", None, None, 0.0),
    # SE (Q4)
    ("n7153255116", "State Dispensary, Nonoi", "13457922190", 92.7322934, 26.2674658, 53.4),
    ("n5501785819", "NH27 · SE Link", "5501785819", None, None, 0.0),
    ("n13457922164", "SE East Junction", "13457922164", None, None, 0.0),
)


def _quadrant(bounds: Bounds, lon: float, lat: float) -> Region:
    for region in ("nw", "ne", "sw", "se"):
        if region_inside(lon, lat, bounds, region):
            return region
    return "nw"


class FixtureRun(BaseModel, frozen=True):
    """Compact synthetic run. An omitted segment has zero overlap and proximity."""

    study_version: str
    graph_sha256: str
    run_id: str
    source: Literal["synthetic"]
    model: None
    observation_date: None
    policy: str
    coverage: Decimal
    radius_m: int
    band_complete: bool
    overlap_m: dict[str, Decimal]
    near_mm: dict[str, int]

    def attach(self, net: Network) -> Network:
        if (self.overlap_m.keys() | self.near_mm.keys()) - net.roads.keys():
            raise ValueError("Stale run segment")
        rows = {
            s: Evidence(
                self.coverage,
                self.overlap_m.get(s, Decimal(0)),
                review=road.review,
                near_mm=self.near_mm.get(s, 0) if self.band_complete else None,
            )
            for s, road in net.roads.items()
        }
        return Network(net.nodes, net.arcs, rows)


class Preset(BaseModel, frozen=True):
    id: str
    label: str
    closed: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    run_id: str | None = None
    radius_m: int | None = None


PRESETS = {
    p.id: p
    for p in [
        Preset(id="open", label="No closures"),
        # Q1 · North-West
        Preset(id="detour", label="Daccapatty link closed", closed=(DETOUR,)),
        Preset(
            id="mission",
            label="Mission Market link closed",
            closed=("w1111058016.31.3218806031-567382382",),
        ),
        Preset(id="approach", label="B.P. Civil Hospital link closed", closed=(CUT,)),
        # Q2 · North-East
        Preset(
            id="karaiyani",
            label="Mini PHC, Karaiyani link closed",
            closed=("w538070216.62.1668477188-6105123657",),
        ),
        Preset(
            id="chakarigaon",
            label="Chakarigaon Bypass link closed",
            closed=("w1111058015.10.567377640-567377641",),
        ),
        Preset(
            id="nagaon_east",
            label="Nagaon Bypass East link closed",
            closed=("w1458012643.3.10594358525-10594358526",),
        ),
        # Q3 · South-West
        Preset(
            id="anurag_point",
            label="NH27 · Anurag Point link closed",
            closed=("w386397329.50.5792961884-5792961886",),
        ),
        Preset(
            id="sw_central",
            label="SW Central Junction link closed",
            closed=("w1463666239.18.13426357744-13426357745",),
        ),
        Preset(
            id="sw_west",
            label="SW South-West Junction link closed",
            closed=("w1463666234.20.13426325671-13426325672",),
        ),
        # Q4 · South-East
        Preset(
            id="nonoi",
            label="State Dispensary, Nonoi link closed",
            closed=("w1138670694.14.13457922190-5501785818",),
        ),
        Preset(
            id="se_link",
            label="NH27 · SE Link closed",
            closed=("w289052045.19.3897173338-5792961959",),
        ),
        Preset(
            id="se_east",
            label="SE East Junction link closed",
            closed=("w1467267295.3.13457922088-13457922164",),
        ),
        Preset(
            id="fixture",
            label="Fixture · synthetic flood flag",
            run_id="fixture-flag-v1",
            radius_m=25,
        ),
    ]
}

# Kept separate from Preset so Saved scenario digests stored in SQLite remain immutable.
PRESET_REGIONS: dict[str, Region] = {
    "detour": "nw",
    "mission": "nw",
    "approach": "nw",
    "karaiyani": "ne",
    "chakarigaon": "ne",
    "nagaon_east": "ne",
    "anurag_point": "sw",
    "sw_central": "sw",
    "sw_west": "sw",
    "nonoi": "se",
    "se_link": "se",
    "se_east": "se",
}


if CUSTOM or BENGAL:
    config = CUSTOM or json.loads((MANIFESTS / "bengal-routing.json").read_bytes())
    GRAPH = config["graph"]
    PRESETS = {"open": PRESETS["open"]}
    PRESET_REGIONS = {}
    for row in config["presets"]:
        PRESETS[row["id"]] = Preset(id=row["id"], label=row["label"], closed=(row["road"],))
        PRESET_REGIONS[row["id"]] = row["region"]
    if BENGAL:
        CUT = PRESETS["approach"].closed[0]
        DETOUR = config["presets"][0]["road"]


class Endpoint(BaseModel):
    id: str
    name: str
    node: str | None
    exclusion: str | None
    lon: float | None = None
    lat: float | None = None
    nearest_lon_lat: tuple[float, float] | None = None
    offset_m: float | None = None
    boundary: bool | None = None
    region: Region | None = None


@dataclass(eq=False)
class Snapshot:
    study: Study
    network: Network
    origins: dict[str, Endpoint]
    hospitals: dict[str, Endpoint]
    fingerprint: str
    node_coords: dict[str, Point] | None = None


@lru_cache(maxsize=3)
def planner_snapshot(snapshot: Snapshot) -> Snapshot:
    """Expose at least 3 distinct linked places per quadrant while keeping the base study intact."""
    geo = snapshot.study.geography
    assert geo
    if BENGAL or CUSTOM:
        return snapshot
    origins = {k: snapshot.origins[k] for k in PLACES}
    coords = snapshot.node_coords or {}
    for pid, name, node, lon, lat, offset_m in EXTRA_PLACES:
        if node not in snapshot.network.nodes or node not in coords:
            raise ValueError(f"Missing road node for extra place {pid}")
        nlon, nlat = coords[node]
        px, py = (nlon, nlat) if lon is None or lat is None else (lon, lat)
        origins[pid] = Endpoint(
            id=pid,
            name=name,
            node=node,
            exclusion=None,
            lon=px,
            lat=py,
            nearest_lon_lat=(nlon, nlat),
            offset_m=offset_m,
            boundary=False,
            region=_quadrant(geo.bounds, px, py),
        )
    return replace(snapshot, origins=origins)


def load(db: Path, expected: str | None) -> Snapshot:
    with connect(db) as conn:
        row = conn.execute(
            "SELECT payload,digest FROM india_studies WHERE id=?", (STUDY,)
        ).fetchone()
    if not row or digest(row["payload"]) != row["digest"]:
        raise ValueError("Study unavailable")
    study = Study.model_validate_json(row["payload"])
    geo = study.geography
    if not geo or geo.graph_sha256 != GRAPH or expected not in (None, GRAPH) or study.id != STUDY:
        raise ValueError("Study version mismatch")
    directory = db.parent / "prepared" / STUDY
    for name in (
        "roads.graphml",
        "roads.geojson",
        "neighbourhoods.geojson",
        "hospitals.geojson",
        "water.geojson",
    ):
        if checksum(directory / name) != geo.files[name]:
            raise ValueError("Artifact mismatch")
    if geo.files["roads.graphml"] != GRAPH:
        raise ValueError("Graph version mismatch")
    return build(directory, row["payload"], row["digest"])


@lru_cache(maxsize=3)
def build(directory: Path, payload: str, fingerprint: str) -> Snapshot:
    study = Study.model_validate_json(payload)
    geo = study.geography
    assert geo
    graph = nx.read_graphml(directory / "roads.graphml", edge_key_type=str, force_multigraph=True)
    if (
        not isinstance(graph, nx.MultiDiGraph)
        or graph.graph["study"] != study.id
        or study.anchor not in graph
    ):
        raise ValueError("Invalid graph")

    def point(node: str) -> Point:
        return graph.nodes[node]["lon"], graph.nodes[node]["lat"]

    def endpoints(name: str) -> dict[str, Endpoint]:
        result = {}
        for f in json.loads((directory / f"{name}.geojson").read_bytes())["features"]:
            p = f["properties"]
            node = p.get("node")
            valid = (
                p["eligible"]
                and node in graph
                and geo.snaps.get(f["id"]) == node
                and p["offset_m"] <= geo.snap_m
            )
            reason = "INVALID_SNAP" if not valid else "BOUNDARY" if p["boundary"] else None
            coords = f["geometry"]["coordinates"]
            lon, lat = float(coords[0]), float(coords[1])
            nearest = p.get("nearest_lon_lat")
            result[f["id"]] = Endpoint(
                id=f["id"],
                name=p["name"],
                node=node if not reason else None,
                exclusion=reason,
                lon=lon,
                lat=lat,
                nearest_lon_lat=(float(nearest[0]), float(nearest[1])) if nearest else None,
                offset_m=float(p["offset_m"]) if p.get("offset_m") is not None else None,
                boundary=bool(p["boundary"]),
                region=_quadrant(geo.bounds, lon, lat),
            )
        return result

    lines = {
        f["id"]: tuple((x, y) for x, y in f["geometry"]["coordinates"])
        for f in json.loads((directory / "roads.geojson").read_bytes())["features"]
    }
    water_file = directory / "water.geojson"
    water_geoms = [shape(f["geometry"]) for f in json.loads(water_file.read_bytes())["features"]]
    if not water_geoms and not CUSTOM:
        raise ValueError("Missing mapped water")
    water_tree = STRtree(water_geoms)
    arcs = []
    for u, v, k, d in graph.edges(data=True, keys=True):
        segment = d["segment"]
        coords = lines[segment]
        if coords[0] != point(u):
            coords = coords[::-1]
        if coords[0] != point(u) or coords[-1] != point(v):
            raise ValueError("Geometry gap")
        group = d.get("reviewed_bridge_group")
        review = next(
            (tag for tag in ("bridge", "tunnel", "layer") if d.get(tag) not in (None, "no", "0")),
            None,
        )
        if group and review == "bridge" and d.get("tunnel") in (None, "no"):
            review = None
        tagged_crossing = d.get("bridge") not in (None, "no", "0", "") or d.get("tunnel") not in (
            None,
            "no",
            "0",
            "",
        )
        water_crossing = (
            not tagged_crossing
            and len(water_tree.query(LineString(coords), predicate="intersects")) > 0
        )
        length = Decimal(str(d["length_m"])) * 1000
        if not length.is_finite() or length != int(length):
            raise ValueError("Invalid millimetre length")
        arcs.append(
            Arc(
                u,
                v,
                json.dumps([u, v, k], separators=(",", ":")),
                segment,
                int(length),
                coords,
                group=group,
                review=review,
                boundary=d["boundary"],
                water_crossing=water_crossing,
            )
        )
    net = Network(graph.nodes, arcs)
    if net.roads.keys() != lines.keys():
        raise ValueError("Physical segment mismatch")
    node_coords = {str(n): (float(d["lon"]), float(d["lat"])) for n, d in graph.nodes(data=True)}
    return Snapshot(
        study, net, endpoints("neighbourhoods"), endpoints("hospitals"), fingerprint, node_coords
    )


@dataclass(eq=False)
class Scenario:
    snapshot: Snapshot
    preset: Preset
    net: Network
    closed: Closures
    fingerprint: str
    policy: str
    scene: str | None = None
    acquired: str | None = None
    detector: str | None = None


def resolve(snapshot: Snapshot, preset: Preset, policy: str) -> Scenario:
    raw = (
        (Path(__file__).parent.parent / "data/fixture-flag-v1.json").read_bytes()
        if preset.run_id
        else b""
    )
    return bind(snapshot, preset, policy, raw)


@lru_cache(maxsize=3)
def fixture_network(net: Network, raw: bytes) -> Network:
    return FixtureRun.model_validate_json(raw).attach(net)


@lru_cache(maxsize=12)
def bind(snapshot: Snapshot, preset: Preset, policy: str, raw: bytes) -> Scenario:
    net = snapshot.network
    closed = Closures(frozenset(preset.closed), frozenset(preset.groups))
    net.validate(closed)
    fingerprint = digest(snapshot.fingerprint + preset.model_dump_json() + policy)
    if preset.run_id:
        run = FixtureRun.model_validate_json(raw)
        if (
            run.run_id != preset.run_id
            or run.policy != policy
            or run.study_version != snapshot.study.id
            or run.graph_sha256 != GRAPH
            or preset.run_id != PRESETS["fixture"].run_id
            or preset.radius_m != run.radius_m
        ):
            raise ValueError("Unknown evidence version")
        net = fixture_network(net, raw)
        fingerprint = digest(fingerprint + run.model_dump_json())
    return Scenario(snapshot, preset, net, closed, fingerprint, policy)
