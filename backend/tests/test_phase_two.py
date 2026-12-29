import json
from pathlib import Path
from tempfile import TemporaryDirectory

import networkx as nx
import pytest
from fastapi.testclient import TestClient

from floodlens.api import create_app
from floodlens.db import migrate, reset_legacy_demo
from floodlens.jobs import check
from floodlens.network import Plan, read_network
from floodlens.prepare import DEFAULT_PLAN, checksum, prepare

# The bridge and tunnel cross geometrically. Their OSM node IDs are disjoint.
XML = """<osm version="0.6">
  <node id="1" lat="26.30" lon="92.680"/>
  <node id="2" lat="26.30" lon="92.682"/>
  <node id="3" lat="26.30" lon="92.684"/>
  <node id="4" lat="26.299" lon="92.681"/>
  <node id="5" lat="26.301" lon="92.681"/>
  <node id="6" lat="26.30" lon="92.685"/>
  <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/>
    <tag k="bridge" v="yes"/><tag k="layer" v="1"/></way>
  <way id="11"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/>
    <tag k="oneway" v="yes"/></way>
  <way id="12"><nd ref="3"/><nd ref="2"/><tag k="highway" v="secondary"/>
    <tag k="oneway" v="-1"/></way>
  <way id="13"><nd ref="4"/><nd ref="5"/><tag k="highway" v="service"/>
    <tag k="tunnel" v="yes"/><tag k="layer" v="-1"/></way>
  <way id="14"><nd ref="3"/><nd ref="6"/><tag k="highway" v="service"/>
    <tag k="access" v="private"/></way>
  <way id="15"><nd ref="2"/><nd ref="6"/><tag k="highway" v="footway"/></way>
</osm>"""


def test_directed_segments_and_graphml() -> None:
    with TemporaryDirectory(prefix="fl-geo-") as temp:
        path = Path(temp)
        osm = path / "tiny.osm"
        osm.write_text(XML, encoding="utf8")
        config = json.loads(DEFAULT_PLAN.read_bytes())
        config.update(
            id="tiny",
            sha256=checksum(osm),
            osm=str(osm),
            anchor="2",
            footprints={},
            bounds=[92.6799, 26.295, 92.69, 26.305],
        )
        plan = Plan.model_validate(config)
        graph, layers, roads = read_network(osm, plan)
        assert len(roads) == 4 and graph.number_of_edges() == 6
        assert len(graph["1"]["2"]) == 2 and len(graph["2"]["1"]) == 1
        assert graph.has_edge("2", "3") and not graph.has_edge("3", "2")
        assert "6" not in graph and nx.number_weakly_connected_components(graph) == 2
        assert not nx.has_path(graph, "1", "5")
        assert list(graph["4"]["5"].values())[0]["tunnel"] == "yes"
        bridge = layers["roads"][0]
        assert bridge["properties"]["boundary"]
        assert 195 < bridge["properties"]["length_m"] < 205
        assert bridge["properties"]["layer"] == "1"
        assert bridge["id"] == list(graph["2"]["1"].values())[0]["segment"]
        manifest = path / "tiny.json"
        manifest.write_text(plan.model_dump_json(), encoding="utf8")
        db = path / "local.sqlite"
        migrate(db)
        prepare(db, manifest)
        saved = nx.read_graphml(
            path / "prepared/tiny/roads.graphml", force_multigraph=True, edge_key_type=str
        )
        assert saved.edges(keys=True) == graph.edges(keys=True)
        assert bridge["id"] == list(saved["2"]["1"].values())[0]["segment"]


def test_nagaon_layers_and_snapshot_integrity() -> None:
    with TemporaryDirectory(prefix="fl-india-") as temp:
        db = Path(temp) / "test.sqlite"
        migrate(db)
        study = prepare(db)
        reset_legacy_demo(db)
        assert prepare(db) == study
        assert study.geography and len(study.origins) == 9 and len(study.hospitals) == 1
        assert "7527 roads" in check(study)
        with TestClient(create_app(db)) as client:
            base = "/api/v1/studies/nagaon-v1/layers/"
            assert len(client.get("/api/v1/studies").json()) == 1
            places = client.get(base + "neighbourhoods").json()["features"]
            assert {p["properties"]["name"] for p in places if not p["properties"]["eligible"]} == {
                "Uriagaon",
                "Morikolong",
            }
            (hospital,) = client.get(base + "hospitals?bbox=92.689,26.344,92.690,26.345").json()[
                "features"
            ]
            assert hospital["properties"]["node"] == "9919169685"
            assert not client.get(base + "hospitals?bbox=92,26,92.1,26.1").json()["features"]
            assert client.get(base + "hospitals?bbox=not-a-box").status_code == 422
            assert client.get(base + "unknown").status_code == 404
            assert not client.get(base + "flood").json()["features"]
            assert len(client.get(base + "coverage").json()["features"]) == 4
            (db.parent / "prepared/nagaon-v1/roads.geojson").write_text("{}")
            assert client.get(base + "roads").status_code == 409
            with pytest.raises(ValueError, match="Artifact mismatch"):
                prepare(db)
