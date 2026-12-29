import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from floodlens.api import create_app
from floodlens.db import ROOT, connect, digest, migrate, reset_legacy_demo
from floodlens.jobs import claim, enqueue, finish, heartbeat, work_once
from floodlens.models import CheckRequest
from floodlens.prepare import prepare


@pytest.fixture
def db() -> Iterator[Path]:
    with TemporaryDirectory(prefix="floodlens-") as temp:
        path = Path(temp) / "test.sqlite"
        migrate(path)
        prepare(path)
        yield path


def test_demo_restart_and_reset(db: Path) -> None:
    migrate(db)
    prepare(db)
    with TestClient(create_app(db)) as client:
        assert client.get("/api/v1/health").json() == {"status": "ok"}
        (study,) = client.get("/api/v1/studies").json()
        assert study["id"] == "nagaon-v1" and len(study["roads"]) == 7527
        body = {"study_id": "nagaon-v1"}
        response = client.post("/api/v1/jobs", json=body)
        assert response.status_code == 202
        queued = response.json()
        assert queued["state"] == "queued"
        assert client.post("/api/v1/jobs", json=body).json()["id"] == queued["id"]

    prepare(db)
    with TestClient(create_app(db)) as client:
        assert work_once(db)
        assert not work_once(db)
        job = client.get("/api/v1/jobs/" + queued["id"]).json()
        assert job["state"] == "succeeded" and job["output_id"]
        assert client.get("/api/v1/jobs?study_id=nagaon-v1").json() == [job]
    with pytest.raises(sqlite3.IntegrityError), connect(db, write=True) as conn:
        conn.execute("UPDATE outputs SET result='changed'")
    with connect(db, write=True) as conn:
        payload = json.dumps({**study, "id": "other", "roads": []})
        conn.execute(
            "INSERT INTO studies(id,payload,digest) VALUES('other',?,?)", (payload, digest(payload))
        )
    other = enqueue(db, CheckRequest(study_id="other"))
    assert other and work_once(db)
    reset_legacy_demo(db)
    with TestClient(create_app(db)) as client:
        assert client.get("/api/v1/jobs?study_id=nagaon-v1").json() == [job]
        failed = client.get("/api/v1/jobs/" + other.id).json()
        assert failed["state"] == "failed" and "positive length" in failed["message"]
        assert len(client.get("/api/v1/studies").json()) == 2


def test_claim_and_retry_limit(db: Path) -> None:
    enqueue(db, CheckRequest(study_id="nagaon-v1"))
    first = claim(db)
    assert first and first.state == "running" and not claim(db)
    for attempt in (2, 3, 4):
        with connect(db, write=True) as conn:
            conn.execute("UPDATE jobs SET heartbeat=0")
        current = claim(db)
        if attempt < 4:
            assert current and current.attempt == attempt
            assert not heartbeat(db, first, 90)
            finish(db, first, "late result")
        else:
            assert current is None
    with connect(db) as conn:
        row = conn.execute("SELECT * FROM jobs").fetchone()
        assert row["error_code"] == "worker_timeout" and row["attempt"] == 3
        assert conn.execute("SELECT COUNT(*) FROM outputs").fetchone()[0] == 0


def test_contract_and_errors(db: Path) -> None:
    app = create_app(db)
    assert app.openapi() == json.loads((ROOT / "contracts/openapi.json").read_bytes())
    with TestClient(app) as client:
        assert client.post("/api/v1/jobs", json={}).json()["field"] == "study_id"
        missing = client.post("/api/v1/jobs", json={"study_id": "missing"})
        assert missing.status_code == 404 and missing.json()["code"] == "unknown_study"
        assert client.get("/api/v1/jobs/missing").status_code == 404


def test_legacy_studies_do_not_reappear(db: Path) -> None:
    old = json.loads((ROOT / "backend/tests/fixtures/toy.json").read_bytes())
    with connect(db, write=True) as conn:
        for study in [
            old,
            {**old, "id": "foreign", "synthetic": False, "geography": {"country": "Spain"}},
        ]:
            payload = json.dumps(study)
            conn.execute(
                "INSERT INTO studies(id,payload,digest,seeded_demo) VALUES(?,?,?,?)",
                (study["id"], payload, digest(payload), int(study["synthetic"])),
            )
        conn.execute(
            "INSERT INTO jobs(id,study_id,kind,input_digest) VALUES('prior','toy-v1','study_check','prior')"
        )
    with TestClient(create_app(db)) as client:
        assert [row["id"] for row in client.get("/api/v1/studies").json()] == ["nagaon-v1"]
        assert client.get("/api/v1/jobs/prior").status_code == 404
        assert client.get("/api/v1/jobs?study_id=toy-v1").json() == []
        assert client.get("/api/v1/studies/foreign/layers/roads").status_code == 404
        assert client.post("/api/v1/jobs", json={"study_id": "toy-v1"}).status_code == 404
        assert claim(db) is None
    reset_legacy_demo(db)
    with connect(db) as conn:
        assert {r["id"] for r in conn.execute("SELECT id FROM studies")} == {"foreign", "nagaon-v1"}
