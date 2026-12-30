"""Publish immutable, local GraphML and GeoJSON study versions."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import networkx as nx

from .db import BENGAL, ROOT, connect, digest
from .models import Geography, Study
from .network import Plan, read_network

_LOCAL_MANIFESTS = Path(__file__).resolve().parents[1] / "manifests"
_MANIFESTS = ROOT / "manifests" if (ROOT / "manifests").is_dir() else _LOCAL_MANIFESTS
DEFAULT_PLAN = _MANIFESTS / ("canning.json" if BENGAL else "nagaon.json")
GRAPH_ARCHIVES = Path(__file__).parent / "data"

# Published IDs identify exact uncompressed GraphML bytes, including the
# original projected doubles and XML encoding. Changing either requires a new ID.
PUBLISHED_GRAPHS = {
    "nagaon-v1": "ce9d6e21dfbceb0b83b85e3937039f951bd9170f3f4d3f872cf27926a7948ca6",
    "canning-v1": "4e0085f8c5c8f6a4d18d70f72f69a9adc3d31a462e0048f029f1ab4845700a6e",
}


def checksum(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(directory: Path, study: Study, plan_hash: str) -> None:
    geo = study.geography
    if geo is None or geo.plan_sha256 != plan_hash:
        raise ValueError("Manifest changed. Assign a new study version.")
    if geo.graph_sha256 != geo.files.get("roads.graphml") or (
        study.id in PUBLISHED_GRAPHS and geo.graph_sha256 != PUBLISHED_GRAPHS[study.id]
    ):
        raise ValueError(f"Graph version mismatch in {study.id}. Rebuild in a fresh directory.")
    for name, expected in geo.files.items():
        if Path(name).name != name or checksum(directory / name) != expected:
            raise ValueError(f"Artifact mismatch in {study.id}")


def publish_graph(target: Path, study_id: str, graph: nx.MultiDiGraph[str]) -> str:
    pin = PUBLISHED_GRAPHS.get(study_id)
    if pin is None:
        nx.write_graphml(graph, target)
    else:
        archive = GRAPH_ARCHIVES / f"{study_id}.graphml.gz"
        target.write_bytes(gzip.decompress(archive.read_bytes()))
    actual = checksum(target)
    if pin is not None and actual != pin:
        raise ValueError(f"Published graph checksum mismatch in {study_id}")
    restored = nx.read_graphml(target, force_multigraph=True, edge_key_type=str)
    if not isinstance(restored, nx.MultiDiGraph) or any(
        restored.graph.get(key) != value for key, value in graph.graph.items()
    ):
        raise ValueError("GraphML study metadata mismatch")
    # Check the independently reconstructed OSM network. Only derived UTM
    # coordinates can differ by sub-micrometre projection roundoff. Never
    # approximate source coordinates, road lengths, tags or the artifact digest.
    if graph.nodes.keys() != restored.nodes.keys():
        raise ValueError("GraphML node set mismatch")
    for node, attrs in graph.nodes(data=True):
        saved = restored.nodes[node]
        if attrs.keys() != saved.keys() or any(
            not math.isclose(value, saved[key], rel_tol=0, abs_tol=1e-7)
            if key in ("x", "y")
            else value != saved[key]
            for key, value in attrs.items()
        ):
            raise ValueError(f"GraphML changed node {node}")
    if graph.size() != restored.size() or any(
        not restored.has_edge(u, v, k) or restored.edges[u, v, k] != data
        for u, v, k, data in graph.edges(keys=True, data=True)
    ):
        raise ValueError("GraphML changed a directed segment")
    return actual


def build(folder: Path, plan: Plan, plan_hash: str) -> Study:
    osm_path = ROOT / plan.osm
    if not osm_path.is_file():
        osm_path = Path(__file__).resolve().parent / "data" / Path(plan.osm).name
    graph, layers, roads = read_network(osm_path, plan)
    target = folder / "roads.graphml"
    files = {target.name: publish_graph(target, plan.id, graph)}
    for name, features in layers.items():
        layer = folder / f"{name}.geojson"
        data = {
            "type": "FeatureCollection",
            "features": features,
            "study": plan.id,
            "source": "Copernicus Sentinel-1"
            if (plan.id == "canning-v1" or plan.id.startswith("custom-")) and name == "coverage"
            else "Sen1Floods11"
            if name == "coverage"
            else "OpenStreetMap contributors"
            if name != "flood"
            else None,
            "date": plan.radar_date
            if name == "coverage"
            else plan.snapshot
            if name != "flood"
            else None,
        }
        layer.write_bytes(json.dumps(data, separators=(",", ":"), allow_nan=False).encode())
        files[layer.name] = checksum(layer)
    snaps = {
        f["id"]: f["properties"]["node"]
        for name in ("neighbourhoods", "hospitals")
        for f in layers[name]
        if f["properties"]["eligible"]
    }
    meta = Geography(
        country=plan.country,
        bounds=plan.bounds,
        snapshot=plan.snapshot,
        radar_date=plan.radar_date,
        crs=plan.crs,
        graph_sha256=files[target.name],
        plan_sha256=plan_hash,
        snap_m=plan.snap_m,
        boundary_m=plan.boundary_m,
        directed_edges=graph.size(),
        nodes=len(graph),
        components=nx.number_weakly_connected_components(graph),
        snaps=snaps,
        layers={k: len(v) for k, v in layers.items()},
        files=files,
    )
    study = Study(
        id=plan.id,
        name=plan.name,
        synthetic=False,
        anchor=plan.anchor,
        roads=roads,
        origins=[f["id"] for f in layers["neighbourhoods"] if f["id"] in snaps],
        hospitals=[f["id"] for f in layers["hospitals"] if f["id"] in snaps],
        geography=meta,
    )
    (folder / "study.json").write_bytes(study.model_dump_json().encode())
    return study


def prepare(db: Path, manifest: Path = DEFAULT_PLAN) -> Study:
    plan = Plan.model_validate_json(manifest.read_bytes())
    fingerprint = digest(plan.model_dump_json())
    directory = db.parent / "prepared" / plan.id
    directory.parent.mkdir(exist_ok=True)
    if not directory.exists():
        with TemporaryDirectory(dir=directory.parent) as temp:
            stage = Path(temp) / "package"
            stage.mkdir()
            study = build(stage, plan, fingerprint)
            stage.rename(directory)
    else:
        study = Study.model_validate_json((directory / "study.json").read_bytes())
    if study.id != plan.id:
        raise ValueError("Study ID mismatch")
    verify(directory, study, fingerprint)
    raw = study.model_dump_json()
    with connect(db, write=True) as conn:
        conn.execute(
            "INSERT INTO studies(id,payload,digest) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
            (study.id, raw, digest(raw)),
        )
        row = conn.execute("SELECT digest FROM studies WHERE id=?", (study.id,)).fetchone()
        if row["digest"] != digest(raw):
            raise ValueError("Study version conflict")
    return study
