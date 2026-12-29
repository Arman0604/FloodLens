"""Exercise the production entry point with real, isolated road packages."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app import app


def test_hosted_switch(tmp_path, monkeypatch):
    db = tmp_path / "floodlens.sqlite3"
    monkeypatch.setenv("FLOODLENS_DB", str(db))
    with TestClient(app) as client:

        def check(root, study_id, other, date):
            studies = client.get(root + "/studies").json()
            assert [s["id"] for s in studies] == [study_id]
            study = studies[0]
            graph = study["geography"]["graph_sha256"]
            base = root + "/studies/" + study_id
            assert client.get(base + "/layers/roads").json()["study"] == study_id
            assert client.get(base + "/scenes").json()["acquired"] == date
            assert client.get(root + "/scenarios", params={"study_id": other}).status_code == 409
            catalog = client.get(root + "/scenarios", params={"study_id": study_id}).json()
            assert catalog["study_version"] == study_id
            assert catalog["graph_sha256"] == graph
            assert len(catalog["origins"]) == 11 and len(catalog["hospitals"]) == 1
            trip = client.get(
                root + "/scenarios/open/routes",
                params={
                    "planner": "true",
                    "origin": catalog["origins"][0]["id"],
                    "destination": catalog["hospitals"][0]["id"],
                    "graph_sha256": graph,
                },
            ).json()
            assert trip["version"]["study_version"] == study_id
            assert trip["current"]["status"] == "FOUND"
            return graph

        with ThreadPoolExecutor(2) as pool:
            assam = pool.submit(check, "/api/v1", "nagaon-v1", "canning-v1", "2016-08-12")
            bengal = pool.submit(check, "/api/bengal/v1", "canning-v1", "nagaon-v1", "2020-05-25")
            assert assam.result() != bengal.result()
        assert client.get("/api/v1/studies").json()[0]["id"] == "nagaon-v1"
        assert (db.parent / "bengal" / db.name).is_file()
        result = client.post(
            "/api/bengal/v1/scenarios",
            json={
                "study_version": "canning-v1",
                "closed_units": [],
                "label": "Bengal only",
            },
        )
        assert result.status_code == 201, result.text
        path = "/scenarios/" + result.json()["id"]
        assert client.get("/api/bengal/v1" + path).json()["label"] == "Bengal only"
        assert client.get("/api/v1" + path).status_code == 422


def test_hosted_artifact_stream():
    # No private radar inputs are required. Simulate a partial binary file from the peer.
    def upstream(request):
        assert request.url.raw_path == b"/api/v1/scenes/abc/artifacts/preview.png?part=a%2Bb"
        assert request.headers["range"] == "bytes=0-3"
        return httpx.Response(
            206,
            headers={"content-type": "image/png", "content-range": "bytes 0-3/10"},
            stream=httpx.ByteStream(b"\x89PNG"),
        )

    gateway = Starlette(routes=app.routes)
    gateway.state.peer = Mock()
    gateway.state.bengal = httpx.AsyncClient(
        base_url="http://127.0.0.1:9999", transport=httpx.MockTransport(upstream)
    )
    with TestClient(gateway) as client:
        url = "/api/bengal/v1/scenes/abc/artifacts/preview.png?part=a%2Bb"
        result = client.get(url, headers={"Range": "bytes=0-3"})
        assert result.status_code == 206
        assert result.content == b"\x89PNG"
        assert result.headers["content-range"] == "bytes 0-3/10"
        assert result.headers["content-type"] == "image/png"
        gateway.state.peer.is_alive.return_value = False
        assert client.get(url).status_code == 503
