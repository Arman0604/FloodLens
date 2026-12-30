"""Resolve a radar footprint and derive route endpoints only from its OSM extract."""

import gzip
import json
import math
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import networkx as nx
from defusedxml import ElementTree as XML
from shapely.geometry import Point, Polygon, box

from .db import CUSTOM_ROOT, digest
from .network import Plan, tags_of
from .network import Point as Coordinate
from .prepare import checksum, prepare
from .radar.profile import Region, region_inside


def download(url: str, cap: int, retries: int = 2) -> bytes:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        req = Request(url, headers={"User-Agent": "FloodLens-local/1.0 (educational flood mapping)"})
        try:
            with urlopen(req, timeout=105) as response:
                data = response.read(cap + 1)
                if len(data) > cap:
                    raise ValueError("Map data exceeds the local limit. Use a smaller radar crop.")
                return bytes(data)
        except ValueError:
            raise
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                import time

                time.sleep(1.5 * (attempt + 1))
    raise ValueError(f"OpenStreetMap service did not respond ({last_error}). Please retry.")


def geography(bounds: list[float], folder: Path) -> tuple[str, str, Path, str]:
    w, s, e, n = bounds
    bbox = ",".join(str(round(x, 6)) for x in (s, w, n, e))
    cache = CUSTOM_ROOT / "maps" / digest(bbox)
    # Reuse existing public extracts, but keep new location lookups session-only.
    if not (cache / "map.osm.gz").is_file() or not (cache / "place.json").is_file():
        cache = folder
    geocode = cache / "place.json"
    if not geocode.exists():
        query = urlencode(
            {
                "format": "jsonv2",
                "lat": round((s + n) / 2, 5),
                "lon": round((w + e) / 2, 5),
                "zoom": 10,
                "accept-language": "en",
            }
        )
        result = json.loads(download("https://nominatim.openstreetmap.org/reverse?" + query, 65536))
        if not result.get("address", {}).get("country"):
            raise ValueError(
                "Unable to identify a country at the radar centre. Check the footprint."
            )
        geocode.write_text(json.dumps(result), encoding="utf8")
    result = json.loads(geocode.read_bytes())
    address = result["address"]
    place = next(
        (
            address[k]
            for k in ("city", "town", "village", "municipality", "county", "state")
            if address.get(k)
        ),
        result.get("name"),
    )
    if not place:
        raise ValueError("Unable to resolve a place for this radar footprint.")
    osm = cache / "map.osm.gz"
    if not osm.exists():
        query = (
            f"[out:xml][timeout:80][bbox:{bbox}];(way[highway];way[waterway];way[natural=water];"
            "way[landuse];way[building];node[place];nwr[amenity=hospital];nwr[healthcare=hospital];"
            ");(._;>>;);out body;"
        )
        encoded = urlencode(dict(data=query))
        data: bytes | None = None
        last_exc: Exception | None = None
        for mirror in (
            "https://overpass-api.de/api/interpreter?",
            "https://overpass.kumi.systems/api/interpreter?",
        ):
            try:
                candidate = download(mirror + encoded, 64000000, retries=1)
                if b"<remark" in candidate or b"</osm>" not in candidate:
                    raise ValueError(
                        "OpenStreetMap returned incomplete data. Retry or use a smaller crop."
                    )
                data = candidate
                break
            except Exception as exc:
                last_exc = exc
        if data is None:
            raise ValueError(
                str(last_exc)
                or "OpenStreetMap returned incomplete data. Retry or use a smaller crop."
            )
        osm.write_bytes(gzip.compress(data, compresslevel=3))
    with gzip.open(osm) as f:
        meta = next((x for _, x in XML.iterparse(f) if x.tag == "meta"), None)
    snapshot = meta.get("osm_base", "")[:10] if meta is not None else ""
    return place, address["country"], osm, snapshot


def select_places(
    plan: Plan,
    root: Any,
    graph: Any,
    locations: dict[str, tuple[str, str]],
    points: dict[str, Coordinate],
    xy: dict[str, Coordinate],
    project: Any,
) -> None:
    if not graph:
        raise ValueError("No drivable roads found in the radar footprint. Select a wider area.")
    main = max(nx.strongly_connected_components(graph), key=len)
    components: list[set[str]] = [set(nodes) for nodes in nx.weakly_connected_components(graph)]
    largest = max(components, key=len)
    plan.anchor = min(largest)
    area = box(*plan.bounds)
    ways = {w.get("id"): w for w in root.findall("way")}
    footprints = {}
    for obj in root:
        tags = tags_of(obj)
        if obj.tag == "node":
            k = obj.get("id")
            if k in xy and tags.get("place") in {"city", "town", "quarter"} and tags.get("name"):
                locations[k] = ("neighbourhoods", tags["name"])
        elif obj.tag in ("way", "relation") and "hospital" in (
            tags.get("amenity"),
            tags.get("healthcare"),
        ):
            members = (
                [obj]
                if obj.tag == "way"
                else [
                    ways[m.get("ref")]
                    for m in obj.findall("member")
                    if m.get("role") != "inner" and m.get("type") == "way" and m.get("ref") in ways
                ]
            )
            rings = [[points[n.get("ref")] for n in w.findall("nd")] for w in members]
            polygons = [Polygon(ring) for ring in rings if len(ring) >= 4 and ring[0] == ring[-1]]
            if not polygons:
                continue
            site = max(polygons, key=lambda p: p.area).buffer(0)
            if site.is_empty:
                continue
            pos = site.representative_point()
            if area.contains(pos):
                k = obj.tag[0] + obj.get("id")
                footprints[k] = site
                points[k] = (pos.x, pos.y)
                xy[k] = project(*points[k])
                locations[k] = (
                    "hospitals",
                    tags.get("name:en") or tags.get("name") or f"Hospital {k}",
                )

    # An unnamed campus polygon may contain an individually tagged hospital building.
    for key, site in footprints.items():
        if locations[key][1] == f"Hospital {key}" and any(
            k != key
            and layer == "hospitals"
            and label != f"Hospital {k}"
            and site.covers(Point(points[k]))
            for k, (layer, label) in locations.items()
        ):
            del locations[key]
    linked = set()
    chosen: dict[str, tuple[str, str]] = {}
    for key, (layer, label) in sorted(locations.items(), key=lambda row: row[1]):
        near = min(graph.nodes, key=lambda n: (math.dist(xy[key], xy[n]), n))
        if math.dist(xy[key], xy[near]) > plan.snap_m or near in linked:
            continue
        if layer == "neighbourhoods" and (near not in main or len(chosen) >= 12):
            continue
        if any(
            label == other and math.dist(xy[key], xy[k]) < 500 for k, (_, other) in chosen.items()
        ):
            continue
        linked.add(near)
        chosen[key] = (layer, label)
    # Fill sparse quadrants with actual junctions, spaced away from already selected endpoints.
    pool = {n for n in main - linked if len(set(graph[n]) | set(graph.pred[n])) >= 3}
    regions: tuple[Region, ...] = ("nw", "ne", "sw", "se", "full")
    for region in regions:

        def inside(k: str, r: Region = region) -> bool:
            return bool(region_inside(*points[k], plan.bounds, r))

        candidates = {n for n in pool if inside(n)}
        minimum = 12 if region == "full" else 3
        while candidates and len(chosen) < 12 and sum(map(inside, chosen)) < minimum:
            node = max(
                candidates,
                key=lambda n: (min((math.dist(xy[n], xy[m]) for m in linked), default=0), n),
            )
            candidates.remove(node)
            pool.remove(node)
            linked.add(node)
            names = sorted({d["name"] for *_, d in graph.edges(node, data=True) if d.get("name")})
            label = " / ".join(names[:2]) or region.upper()
            chosen[node] = ("neighbourhoods", f"{label} · Junction {node[-4:]}")
    if len(chosen) < 2:
        for node in sorted(main - linked):
            chosen[node] = ("neighbourhoods", f"Road node {node}")
            if len(chosen) >= 2:
                break
    locations.clear()
    city = plan.name.split(",")[0].casefold()
    locations.update(sorted(chosen.items(), key=lambda row: row[1][1].casefold() != city))


def build_map(folder: Path, profile: dict[str, Any], db: Path) -> None:
    place, country, osm, snapshot = geography(profile["bounds"], folder)
    plan = Plan(
        id=folder.name,
        name=f"{place}, {country}",
        country=country,
        bounds=profile["bounds"],
        crs=profile["crs"],
        snapshot=snapshot,
        osm=osm.as_posix(),
        sha256=checksum(osm),
        snap_m=300,
        boundary_m=0,
        anchor="",
        footprints={profile["tile"]: profile["bounds"]},
        radar_date=profile["date"],
    )
    manifest = folder / "plan.json"
    manifest.write_text(plan.model_dump_json(), encoding="utf8")
    study = prepare(db, manifest)
    assert study.geography
    package = folder / "prepared" / study.id

    def layer(name: str) -> list[dict[str, Any]]:
        return list(json.loads((package / f"{name}.geojson").read_bytes())["features"])

    hospitals = layer("hospitals")
    profile.update(
        name=plan.name,
        country=country,
        place=place,
        graph=study.geography.graph_sha256,
        hospital=hospitals[0]["geometry"]["coordinates"] if hospitals else None,
        presets=[],
    )
    incoming = {}
    for road in study.roads:
        incoming[road.end] = road.unit
        if not road.oneway:
            incoming[road.start] = road.unit
    for item in hospitals + layer("neighbourhoods"):
        p = item["properties"]
        unit = incoming.get(p["node"])
        if not unit:
            continue
        region = next(
            (
                r
                for r in ("nw", "ne", "sw", "se")
                if region_inside(
                    item["geometry"]["coordinates"][0],
                    item["geometry"]["coordinates"][1],
                    plan.bounds,
                    r,
                )
            ),
            None,
        )
        profile["presets"].append(
            dict(
                id="near_" + item["id"],
                label="Closed link · " + p["name"],
                road=unit,
                region=region,
            )
        )
