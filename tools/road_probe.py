"""Small connectivity check for a frozen OSM extract, not a routing engine."""

import xml.etree.ElementTree as ET
from itertools import pairwise

import networkx as nx


def tags(element):
    return {item.get("k"): item.get("v") for item in element.findall("tag")}


def read_roads(path, bounds):
    west, south, east, north = bounds
    root = ET.parse(path).getroot()
    points = {}
    places = {}
    for node in root.findall("node"):
        x, y = float(node.get("lon")), float(node.get("lat"))
        if west <= x <= east and south <= y <= north:
            key = node.get("id")
            points[key] = x, y
            info = tags(node)
            if info.get("place") in {"neighbourhood", "hamlet", "village"}:
                places[key] = info.get("name")

    roads = nx.MultiDiGraph()
    allowed = {"primary", "secondary", "tertiary", "unclassified", "residential",
               "living_street", "service", "primary_link", "secondary_link", "tertiary_link"}
    for way in root.findall("way"):
        info = tags(way)
        if info.get("highway") not in allowed or info.get("area") == "yes":
            continue
        if any(info.get(k) in {"private", "no"} for k in
               ("access", "vehicle", "motor_vehicle", "motorcar")):
            continue
        default = "yes" if info.get("junction") == "roundabout" else "no"
        direction = info.get("oneway", default)
        for a, b in pairwise(nd.get("ref") for nd in way.findall("nd")):
            if a not in points or b not in points or a == b:
                continue
            if direction in {"yes", "true", "1", "no", "false", "0"}:
                roads.add_edge(a, b, key=way.get("id"), **info)
            if direction in {"-1", "no", "false", "0"}:
                roads.add_edge(b, a, key=way.get("id"), **info)
    return roads, points, places

def check_access(path, bounds, probe):
    roads, points, places = read_roads(path, bounds)
    junctions = sum(degree >= 3 for _, degree in nx.Graph(roads).degree())
    origin, hospital = probe["origin_node"], probe["hospital_node"]
    place = probe["place_id"]
    hospital_id = probe["hospital_id"]
    facility = ET.parse(path).find(f"./node[@id='{hospital_id}']")
    if facility is None or tags(facility).get("amenity") != "hospital":
        raise ValueError("Missing mapped hospital")
    if not junctions or probe["synthetic_hospital"] or place not in places:
        raise ValueError("Expected junctions, a mapped place and a mapped hospital")
    if not nx.has_path(roads, origin, hospital):
        raise ValueError("Baseline pair is disconnected")
    a, b = probe["close"]["nodes"]
    way = probe["close"]["way"]
    for start, end in [(a, b), (b, a)]:
        roads.remove_edge(start, end, key=way)
    if nx.has_path(roads, origin, hospital):
        raise ValueError("Expected the selected closure to break access")
    return {
        "junctions": junctions,
        "road_nodes": len(roads),
        "origin": places[place],
        "place_lon_lat": points[place],
        "origin_lon_lat": points[origin],
        "hospital": tags(facility)["name"],
        "hospital_lon_lat": points[hospital_id],
        "hospital_road_node_lon_lat": points[hospital],
        "closure_lon_lat": [points[a], points[b]],
        "baseline_reachable": True,
        "closed_reachable": False,
    }
