"""Render study locator maps from the pinned OSM and WorldCover layers."""

import json
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
for city, db, center, span in [
    ("nagaon", "local", (92.691, 26.3425), 0.047),
    ("canning", "local/bengal", (88.663, 22.3155), 0.047),
]:
    d = ROOT / "data" / db / "prepared" / (city + "-v1")
    web = ROOT / "apps/web/public"
    im = Image.new("RGB", (2160, 960), "#edf2ef")
    draw = ImageDraw.Draw(im)

    def xy(q):
        return (1080 + (q[0] - center[0]) * 2160 / span, 480 - (q[1] - center[1]) * 2360 / span)

    for layer in ["vegetation", "water", "buildings", "roads", "hospitals"]:
        file = (
            web / (city + "-vegetation.geojson")
            if layer == "vegetation"
            else d / (layer + ".geojson")
        )
        items = json.loads(file.read_bytes())["features"]
        for f in items:
            typ = f["geometry"]["type"]
            if typ == "GeometryCollection":
                continue
            value = f["geometry"]["coordinates"]
            p = f["properties"]
            if layer == "roads":
                wide = p["highway"] in ("primary", "trunk", "secondary", "tertiary")
                draw.line(
                    list(map(xy, value)),
                    fill="#829bb2" if wide else "#b0c2cf",
                    width=11 if wide else 6,
                )
                draw.line(list(map(xy, value)), fill="white", width=6 if wide else 3)
            elif layer == "hospitals":
                x, y = xy(value)
                for r, color in [(67, "#ffffff"), (54, "#006f68")]:
                    draw.ellipse((x - r, y - r, x + r, y + r), fill=color)
                draw.line([(x - 32, y), (x + 32, y)], fill="white", width=18)
                draw.line([(x, y - 32), (x, y + 32)], fill="white", width=18)
            elif "Polygon" in typ:
                for poly in value if typ == "MultiPolygon" else [value]:
                    draw.polygon(
                        list(map(xy, poly[0])),
                        fill={
                            "water": "#69c9ec",
                            "buildings": "#cbd5db",
                            "vegetation": "#bfdfc5" if p.get("cover") == "trees" else "#d7e9ce",
                        }[layer],
                    )
                    for hole in poly[1:]:
                        draw.polygon(list(map(xy, hole)), fill="#edf2ef")
            elif layer == "water":
                for line in value if typ == "MultiLineString" else [value]:
                    draw.line(list(map(xy, line)), fill="#69c9ec", width=8)
    im.resize((1080, 480), Image.Resampling.LANCZOS).save(
        web / (city + "-locator.webp"), quality=90
    )
