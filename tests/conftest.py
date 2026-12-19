from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from datadna.api import create_app
from datadna.db import make_engine
from datadna.worker import run_one


@pytest.fixture
def laboratory(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_DIR", str(tmp_path / "artifacts"))
    engine = make_engine(f"sqlite:///{Path(tmp_path) / 'laboratory.sqlite'}")
    with TestClient(create_app(engine, run_local_worker=False)) as client:
        dataset_id = client.post("/api/demo/baseline").json()["id"]
        assert run_one(engine)
        yield client, engine, dataset_id
    engine.dispose()


def drain(engine):
    for _ in range(20):
        if not run_one(engine):
            return
    raise AssertionError("Queue failed to drain")
