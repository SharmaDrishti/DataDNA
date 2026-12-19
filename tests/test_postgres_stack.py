"""Opt-in integration checks against the dedicated Docker Compose stack."""
import os
import subprocess
import time

import httpx
import pytest
from sqlalchemy import func, select, update

from datadna.db import make_engine, sandbox

BASE = os.getenv("DATADNA_POSTGRES_API")
pytestmark = [pytest.mark.postgres, pytest.mark.skipif(not BASE, reason="requires Compose PostgreSQL integration")]


def wait_for(check, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(.45)
    raise AssertionError("Timed out waiting for PostgreSQL stack")


def command(*args):
    subprocess.run(["docker", "compose", *args], check=True, timeout=90)


def test_wal_disconnect_checkpoint_and_recovery():
    connection_url = os.environ["DATADNA_POSTGRES_DSN"]
    engine = make_engine(connection_url)
    with httpx.Client(base_url=BASE, timeout=15) as client:
        assert client.get("/api/health").json()["database"] == "postgresql"
        assert wait_for(lambda: client.get("/api/monitoring").json()["wal"]["active"])
        dataset = client.post("/api/demo/baseline").json()["id"]
        wait_for(lambda: client.get(f"/api/datasets/{dataset}").json()["state"] == "ready")
        command("stop", "cdc")
        try:
            response = client.post("/api/simulations", json={
                "dataset_id": dataset, "failures": ["duplicate_transactions"], "percentage": 3,
            })
            assert response.status_code == 202, response.text
            sid = response.json()["id"]
            wait_for(lambda: client.get(f"/api/simulations/{sid}").json()["state"] == "awaiting_change")
            assert client.get(f"/api/incidents/{sid}/changes").json() == []
        finally:
            command("start", "cdc")

        def state(expected):
            row = client.get(f"/api/simulations/{sid}").json()
            return row if row["state"] == expected else None

        active = wait_for(lambda: state("active"))
        evidence = client.get(f"/api/incidents/{sid}/evidence").json()
        assert evidence["wal_inserts"] == active["impact"]["corrupted_records"]
        assert evidence["first_change"]["position"]
        with engine.begin() as connection:
            row = connection.execute(select(sandbox).where(sandbox.c.simulation_id == sid).limit(1)).mappings().one()
            connection.execute(update(sandbox).where(sandbox.c.simulation_id == sid,
                sandbox.c.change_id == row["change_id"]).values(after={**row["after"], "integration_probe": True}))
        wait_for(lambda: any(item["operation"] == "UPDATE" for item in client.get(f"/api/incidents/{sid}/changes").json()))
        plan = client.post(f"/api/recovery/{sid}/preview").json()
        assert client.post(f"/api/recovery/{sid}/execute",
                           json={"preview_id": plan["preview_id"], "approved": True}).status_code == 202
        assert wait_for(lambda: state("recovered"))["verification"]["reconciled"]
        events = wait_for(lambda: (rows if sum(r["operation"] == "DELETE" for r in rows) == evidence["wal_inserts"] else None)
                          if (rows := client.get(f"/api/incidents/{sid}/changes", params={"limit": 100}).json()) else None)
        assert len(events) == evidence["wal_inserts"] * 2 + 1
        assert set(row["payload"]["transport"] for row in events) == {"pgoutput"}
        assert len({row["id"] for row in events}) == len(events)
        with engine.connect() as connection:
            assert connection.scalar(select(func.count()).select_from(sandbox).where(sandbox.c.simulation_id == sid)) == 0
        for query in ("reconciliation", "rolling", "temporal", "metrics", "jsonb", "spatial", "fuzzy", "logs", "timeseries"):
            result = client.get(f"/api/sql/{query}", params={"dataset_id": dataset})
            assert result.status_code == 200, (query, result.text)
            assert result.json()["plan"]["Plan"]["Node Type"]
        assert client.get("/api/knowledge", params={"q": "duplicate settlement"}).json()[0]["title"] == "Duplicate financial transactions"
        assert client.get("/api/knowledge", params={"q": "duplicate settlement", "mode": "text"}).json()
    engine.dispose()
