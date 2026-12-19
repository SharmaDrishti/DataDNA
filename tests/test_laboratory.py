from collections import Counter

import pytest
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from datadna import db
from datadna.contracts import Failure
from datadna.enterprise import NODES, validate
from datadna.worker import run_one

from conftest import drain


def run_incident(client, engine, dataset, **options):
    response = client.post("/api/simulations", json={"dataset_id": dataset, **options})
    assert response.status_code == 202, response.text
    sid = response.json()["id"]
    drain(engine)
    simulation = client.get(f"/api/simulations/{sid}").json()
    assert simulation["state"] == "active", simulation
    return simulation


def test_reproducible_baseline_and_constraint(laboratory):
    client, engine, baseline = laboratory
    other = client.post("/api/datasets", json={"size": "small", "seed": 42}).json()["id"]
    drain(engine)
    first = client.get(f"/api/datasets/{baseline}").json()
    second = client.get(f"/api/datasets/{other}").json()
    assert first["summary"] == second["summary"]
    assert 9000 < first["summary"]["records"] < 11000
    assert first["summary"]["counts"]["refunds"] > 0
    with engine.begin() as connection:
        assert validate(connection, baseline)["reconciled"]
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(update(db.orders).where(db.orders.c.dataset_id == baseline).values(customer_id="bad"))
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(delete(db.activity))


@pytest.mark.parametrize("failure", list(Failure))
def test_all_failure_scenarios(laboratory, failure):
    client, engine, dataset = laboratory
    sim = run_incident(client, engine, dataset, failures=[failure.value], percentage=10)
    sid = sim["id"]
    assert sim["impact"]["corrupted_records"] > 0
    assert sim["impact"]["affected_customers"] > 0
    assert sim["impact"]["affected_systems"] > 0
    assert client.get(f"/api/incidents/{sid}/evidence").json()["classification"] == "experimentally_verified"
    with engine.connect() as connection:
        assert validate(connection, dataset)["reconciled"]
        assert connection.scalar(select(func.count()).select_from(db.labels).where(
            db.labels.c.simulation_id == sid, db.labels.c.failure == failure.value)) > 0


def test_duplicate_end_to_end_with_websocket(laboratory):
    client, engine, dataset = laboratory
    sim = run_incident(client, engine, dataset, failures=[Failure.duplicate])
    sid, impact = sim["id"], sim["impact"]
    evidence = client.get(f"/api/incidents/{sid}/evidence").json()
    assert evidence["inferred_root"] == "payments"
    assert evidence["wal_inserts"] == 0 and evidence["first_change"]["position"] is None
    assert evidence["similar"][0]["id"] == f"catalog-{Failure.duplicate}"
    assert "finance" in impact["downstream_systems"]
    assert impact["reporting_discrepancy_cents"] == impact["simulated_exposure_cents"] > 0
    assert impact["duplicate_exposure_cents"] == impact["simulated_exposure_cents"]
    with engine.connect() as connection:
        finance = connection.execute(select(db.projections).where(
            db.projections.c.simulation_id == sid, db.projections.c.node == "finance")).mappings().all()
        assert sum(row["after"]["booked_cents"] - row["before"]["booked_cents"] for row in finance) == impact["simulated_exposure_cents"]
    assert len(client.get(f"/api/incidents/{sid}/anomalies").json()) == impact["corrupted_records"]
    assert any(row["transactions"] > row["baseline"] for row in client.get(f"/api/incidents/{sid}/rolling").json())
    assert client.post(f"/api/recovery/{sid}/execute", json={"preview_id": "bogus", "approved": False}).status_code == 422
    assert client.get(f"/api/simulations/{sid}").json()["state"] == "active"
    plan = client.post(f"/api/recovery/{sid}/preview").json()
    assert plan["examples"][0]["changes"]
    approval = {"preview_id": plan["preview_id"], "approved": True}
    assert client.post(f"/api/recovery/{sid}/execute", json=approval).status_code == 202
    assert client.post(f"/api/recovery/{sid}/execute", json=approval).status_code == 202
    drain(engine)
    recovered = client.get(f"/api/simulations/{sid}").json()
    assert recovered["state"] == "recovered"
    assert recovered["verification"]["reconciled"]
    assert recovered["verification"]["remaining_corrupted_records"] == 0
    assert recovered["verification"]["simulated_exposure_after_cents"] == 0
    stream = client.get(f"/api/incidents/{sid}/changes").json()
    assert set(Counter(item["operation"] for item in stream)) == {"INSERT", "DELETE"}
    with client.websocket_connect("/api/live") as socket:
        event = socket.receive_json()
        assert event["kind"] == "baseline_queued"
    with client.websocket_connect(f"/api/live?after={event['id']}") as socket:
        assert socket.receive_json()["id"] > event["id"]


def test_controls_and_one_hop_replay(laboratory):
    client, engine, dataset = laboratory
    sid = client.post("/api/simulations", json={"dataset_id": dataset, "failures": [Failure.duplicate, Failure.reconcile],
                                               "propagate": False}).json()["id"]
    assert client.post(f"/api/simulations/{sid}/pause").json()["state"] == "paused"
    assert run_one(engine)  # Paused work defers without consuming an attempt.
    with engine.begin() as connection:
        from datetime import timedelta

        connection.execute(update(db.jobs).where(db.jobs.c.subject == sid).values(available_at=db.now() - timedelta(seconds=1)))
    assert client.post(f"/api/simulations/{sid}/resume").json()["state"] == "queued"
    drain(engine)
    original = client.get(f"/api/simulations/{sid}").json()
    assert original["impact"]["depth"] == 0
    replay = client.post(f"/api/simulations/{sid}/replay").json()["id"]
    drain(engine)
    assert client.get(f"/api/simulations/{replay}").json()["impact"] == original["impact"]
    reset = client.post(f"/api/simulations/{sid}/reset").json()
    assert reset["state"] == "draft"
    assert client.get(f"/api/incidents/{reset['id']}/changes").json() == []


def test_bounded_traversal_and_sql(laboratory):
    client, engine, dataset = laboratory
    with engine.begin() as connection:
        connection.execute(insert(db.edges).values(source="warehouse", target="orders"))
    down = client.get("/api/lineage", params={"root": "orders"}).json()["traversal"]
    assert len(down) <= len(NODES)
    assert len({row["node"] for row in down}) == len(down)
    assert all(len(path["path"]) == len(set(path["path"])) for path in down)
    up = client.get("/api/lineage", params={"root": "finance", "direction": "upstream", "depth": 2}).json()["traversal"]
    assert all(path["depth"] <= 2 for path in up)
    for name in ("reconciliation", "rolling", "temporal", "metrics"):
        result = client.get(f"/api/sql/{name}", params={"dataset_id": dataset}).json()
        assert result["rows"] and result["plan"]
    assert client.get("/api/sql/unknown").status_code == 404
    assert client.get("/api/sql/jsonb").status_code == 409
    assert "datadna_queue_depth" in client.get("/metrics").text


def test_models_artifacts_and_holdout(laboratory):
    client, engine, dataset = laboratory
    job = client.post(f"/api/models/train/{dataset}").json()
    drain(engine)
    result = client.get("/api/models/evaluations").json()[0]
    assert result["id"] == job["id"]
    for name in ("z_score", "robust_z", "isolation_forest", "autoencoder", "rules"):
        model = result["result"]["models"][name]
        assert sum(model["confusion"].values()) == 500
        assert 0 <= model["precision"] <= 1
        assert len(model["category_recall"]) == len(Failure)
    assert any(row["significant"] for row in result["result"]["drift"])
    sim = run_incident(client, engine, dataset, failures=[Failure.duplicate])
    detected = client.get(f"/api/incidents/{sim['id']}/anomalies").json()
    assert detected[0]["evidence"]["model"]["artifact_id"] == job["id"]


def test_simultaneous_sources_merge_and_stale_recovery_rolls_back(laboratory):
    from datetime import timedelta

    client, engine, dataset = laboratory
    sim = run_incident(client, engine, dataset, failures=[Failure.duplicate, Failure.delay])
    sid = sim["id"]
    finance = client.get(f"/api/lineage/{sid}/projections", params={"node": "finance"}).json()
    assert len(finance) == sim["impact"]["affected_orders"]
    assert all(row["after"]["booked_cents"] == 0 for row in finance)
    assert sum(row["after"]["booked_cents"] - row["before"]["booked_cents"] for row in finance) == sim["impact"]["reporting_discrepancy_cents"]
    plan = client.post(f"/api/recovery/{sid}/preview").json()
    with engine.begin() as connection:
        row = connection.execute(select(db.sandbox).where(db.sandbox.c.simulation_id == sid).limit(1)).mappings().one()
        connection.execute(update(db.sandbox).where(db.sandbox.c.simulation_id == sid,
                           db.sandbox.c.change_id == row["change_id"]).values(after={**row["after"], "later_edit": True}))
    assert client.post(f"/api/recovery/{sid}/execute", json={"preview_id": plan["preview_id"], "approved": True}).status_code == 202
    for _ in range(3):
        with engine.begin() as connection:
            connection.execute(update(db.jobs).where(db.jobs.c.subject == sid, db.jobs.c.operation == "recover")
                               .values(available_at=db.now() - timedelta(seconds=1)))
        assert run_one(engine)
    outcome = client.get(f"/api/simulations/{sid}").json()
    assert outcome["state"] == "active" and outcome["verification"] is None
    assert "stale" in outcome["error"]
    assert client.get(f"/api/lineage/{sid}/projections", params={"node": "finance"}).json() == finance
