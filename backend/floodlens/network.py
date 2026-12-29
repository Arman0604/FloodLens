"""Prepare an unsimplified directed network and display features from archived OSM."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
from itertools import pairwise
from pathlib import Path
from typing import Any

import networkx as nx
from defusedxml import ElementTree as XML
from pydantic import BaseModel, Field
from pyproj import CRS, Transformer
from shapely.geometry import LineString, Polygon, box, mapping
from shapely.geometry.base import BaseGeometry

from .models import Road

DRIVE = {
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "residential",
    "service",
    "living_street",
    "unclassified",
    "motorway_link",
    "trunk_link",
    "primary_link",
    "secondary_link",
    "tertiary_link",
}
TAGS = {
    "highway",
    "name",
    "ref",
    "access",
    "motorcar",
    "motor_vehicle",
    "vehicle",
    "oneway",
    "bridge",
    "tunnel",
    "layer",
    "junction",
    "service",
}
LAYERS = (
    "land",
    "water",
    "buildings",
    "roads",
    "neighbourhoods",
    "hospitals",
    "anchor",
    "coverage",
    "flood",
)
Feature = dict[str, Any]
Layers = dict[str, list[Feature]]
Point = tuple[float, float]


class Plan(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str
    country: str
    bounds: tuple[float, float, float, float]
    crs: str
    snapshot: str
    osm: str
    sha256: str
    snap_m: float = Field(gt=0)
    boundary_m: float = Field(ge=0)
    anchor: str
    footprints: dict[str, tuple[float, float, float, float]]
    radar_date: str


def direction(tags: dict[str, str]) -> int | None:
    """0 both directions, 1 forward, -1 reverse, None excluded."""
    road = tags.get("highway")
    if road not in DRIVE or tags.get("area") == "yes":
        return None
    if any(
        tags.get(t, "yes") not in {"yes", "permissive", "designated", "public"}
        for t in ("access", "vehicle", "motor_vehicle", "motorcar")
    ):
        return None
    if tags.get("service") in {"driveway", "parking_aisle", "emergency_access", "private"}:
        return None
    implied = road == "motorway" or tags.get("junction") in {"roundabout", "circular"}
    value = tags.get("oneway", "yes" if implied else "no")
    if value in {"yes", "true", "1"}:
        return 1
    if value == "-1":
        return -1
    return 0 if value in {"no", "false", "0"} else None


def feature(key: str, geometry: Feature, **properties: Any) -> Feature:
    return {"type": "Feature", "id": key, "geometry": geometry, "properties": properties}


def tags_of(element: Any) -> dict[str, str]:
    return {t.attrib["k"]: t.attrib["v"] for t in element.findall("tag")}


def polygon_layer(tags: dict[str, str]) -> str | None:
    if tags.get("building", "no") != "no":
        return "buildings"
    if tags.get("natural") == "water" or tags.get("waterway") == "riverbank":
        return "water"
    if (
        "landuse" in tags
        or tags.get("leisure") == "park"
        or tags.get("natural") in {"wood", "grassland"}
    ):
        return "land"
    return None


def add_context(
    layers: Layers, key: str, tags: dict[str, str], coords: list[Point], area: Polygon
) -> None:
    layer = polygon_layer(tags)
    shape: BaseGeometry
    if layer and len(coords) >= 4 and coords[0] == coords[-1]:
        shape = Polygon(coords)
        if not shape.is_valid:
            shape = shape.buffer(0)
    elif "waterway" in tags and len(coords) > 1:
        layer = "water"
        shape = LineString(coords)
    else:
        return
    shape = shape.intersection(area)
    if not shape.is_empty and shape.geom_type in {
        "Polygon",
        "MultiPolygon",
        "LineString",
        "MultiLineString",
    }:
        layers[layer].append(
            feature(
                "w" + key,
                mapping(shape),
                name=tags.get("name", ""),
                category=next(
                    (
                        tags[t]
                        for t in ["building", "waterway", "landuse", "natural", "leisure"]
                        if t in tags
                    ),
                    "",
                ),
            )
        )


def read_network(path: Path, plan: Plan) -> tuple[nx.MultiDiGraph[str], Layers, list[Road]]:
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != plan.sha256:
        raise ValueError("OSM checksum mismatch")
    root = XML.fromstring(gzip.decompress(content) if path.suffix == ".gz" else content)
    west, south, east, north = plan.bounds
    crs = CRS(plan.crs)
    if not (
        -180 <= west < east <= 180
        and -90 <= south < north <= 90
        and crs.is_projected
        and crs.axis_info[0].unit_conversion_factor == 1
    ):
        raise ValueError("Expected ordered geographic bounds and a metric projected CRS")
    project = Transformer.from_crs(4326, crs, always_xy=True).transform
    area = box(*plan.bounds)
    border = LineString([project(x, y) for x, y in area.exterior.coords])
    points: dict[str, Point] = {}
    xy: dict[str, Point] = {}
    locations: dict[str, tuple[str, str]] = {}
    for node in root.findall("node"):
        key = node.attrib["id"]
        x, y = float(node.attrib["lon"]), float(node.attrib["lat"])
        points[key] = (x, y)
        if not (west <= x <= east and south <= y <= north):
            continue
        xy[key] = project(x, y)
        tags = tags_of(node)
        label = tags.get("name:en") or tags.get("name", key)
        if tags.get("amenity") == "hospital" or tags.get("healthcare") == "hospital":
            locations[key] = ("hospitals", label)
        elif tags.get("place") in {"neighbourhood", "village", "hamlet", "suburb"}:
            locations[key] = ("neighbourhoods", label)
    if plan.id == "canning-v1":
        # Node IDs and the OSM way centroid are pinned alongside the extract.
        places = json.loads(path.with_name("canning-places.json").read_bytes())
        locations.clear()
        for key, item in places.items():
            if key.startswith("w"):
                way = root.find(f"way[@id='{key[1:]}']")
                assert way is not None
                poly = Polygon([points[n.attrib["ref"]] for n in way.findall("nd")])
                points[key] = (poly.centroid.x, poly.centroid.y)
                xy[key] = project(*points[key])
            locations[key] = (item["layer"], item["name"])
    graph: nx.MultiDiGraph[str] = nx.MultiDiGraph(crs=plan.crs, study=plan.id, source=plan.sha256)
    layers: Layers = {k: [] for k in LAYERS}
    roads = []
    for way in root.findall("way"):
        wid = way.attrib["id"]
        refs = [n.attrib["ref"] for n in way.findall("nd")]
        if not all(ref in points for ref in refs):
            raise ValueError(f"Missing node reference in way {wid}")
        tags = tags_of(way)
        # A culvert carries water below the road. It is not a surface river barrier.
        underground = (
            plan.id.startswith("custom-")
            and "waterway" in tags
            and (
                tags.get("tunnel") in {"yes", "culvert", "flooded"}
                or tags.get("location") == "underground"
                or tags.get("layer", "").startswith("-")
            )
        )
        if not underground:
            add_context(layers, wid, tags, [points[r] for r in refs], area)
        mode = direction(tags)
        if mode is None:
            continue
        # Create both arcs from one consecutive OSM pair, never by spatial intersection.
        for index, (u, v) in enumerate(pairwise(refs)):
            if u not in xy or v not in xy or u == v:
                continue
            if mode == -1:
                u, v = v, u
            length = round(math.dist(xy[u], xy[v]), 3)
            if not math.isfinite(length) or length <= 0:
                continue
            segment = f"w{wid}.{index}.{min(u, v)}-{max(u, v)}"
            boundary = border.distance(LineString([xy[u], xy[v]])) <= plan.boundary_m
            attrs: dict[str, Any] = {t: tags[t] for t in sorted(TAGS) if t in tags}
            attrs.update(
                segment=segment, way=wid, length_m=length, boundary=boundary, one_way=mode != 0
            )
            for n in (u, v):
                graph.add_node(n, x=xy[n][0], y=xy[n][1], lon=points[n][0], lat=points[n][1])
            for src, dst in [(u, v)] if mode else [(u, v), (v, u)]:
                edge = f"{segment}:{src}>{dst}"
                graph.add_edge(src, dst, key=edge, edge_id=edge, **attrs)
            roads.append(Road(unit=segment, start=u, end=v, length_m=length, oneway=bool(mode)))
            layers["roads"].append(
                feature(
                    segment,
                    {"type": "LineString", "coordinates": [points[u], points[v]]},
                    start=u,
                    end=v,
                    **attrs,
                )
            )
    if plan.id.startswith("custom-"):
        from .custom_map import select_places

        select_places(plan, root, graph, locations, points, xy, project)
    if not graph or plan.anchor not in max(nx.weakly_connected_components(graph), key=len):
        raise ValueError("Anchor must be on the largest road component")
    for key, (layer, name) in locations.items():
        nearest = min(graph.nodes, key=lambda n: (math.dist(xy[key], xy[n]), n))
        distance = math.dist(xy[key], xy[nearest])
        layers[layer].append(
            feature(
                key if key.startswith(("w", "r")) else "n" + key,
                {"type": "Point", "coordinates": points[key]},
                name=name,
                node=nearest if distance <= plan.snap_m else None,
                offset_m=round(distance, 2),
                nearest=nearest,
                nearest_lon_lat=points[nearest],
                eligible=distance <= plan.snap_m,
                boundary=border.distance(LineString([xy[key], xy[nearest]])) <= plan.boundary_m,
            )
        )
    layers["anchor"].append(
        feature(
            "n" + plan.anchor,
            {"type": "Point", "coordinates": points[plan.anchor]},
            name="Network anchor",
            node=plan.anchor,
        )
    )
    for tile, bounds in plan.footprints.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+", tile):
            raise ValueError("Invalid chip identifier")
        clipped = area.intersection(box(*bounds))
        if clipped.area > 0:
            layers["coverage"].append(feature(tile, mapping(clipped), name=tile))
    return graph, layers, roads
