"""Run repeatable local benchmarks against a temporary SQLite lab or a dedicated PostgreSQL lab."""
import argparse
import json
import os
import platform
import resource
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from datadna.api import create_app
from datadna.db import make_engine, orders
from datadna.explorer import run
from datadna.knowledge import search
from datadna.worker import run_one


def time_ms(call):
    begin = time.perf_counter()
    result = call()
    return result, (time.perf_counter() - begin) * 1000


def median_ms(call, repetitions=11):
    call()
    return round(statistics.median(time_ms(call)[1] for _ in range(repetitions)), 3)


def host():
    chip = None
    if platform.system() == "Darwin":
        output = subprocess.run(["/usr/sbin/system_profiler", "SPHardwareDataType"],
                                capture_output=True, text=True, check=False).stdout
        chip = next((line.strip().removeprefix("Chip: ") for line in output.splitlines()
                     if line.strip().startswith("Chip: ")), None)
    return dict(os=platform.platform(), architecture=platform.machine(), chip=chip,
                logical_cpus=os.cpu_count(), python=platform.python_version())


def wait_until(engine, condition, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if value := condition():
            return value
        if not run_one(engine):
            time.sleep(.06)
    raise TimeoutError("Benchmark operation did not complete")


def exercise(client, engine, size, run_models):
    dataset_id = client.post("/api/datasets", json={"size": size, "seed": 42}).json()["id"]

    def ready():
        data = client.get(f"/api/datasets/{dataset_id}").json()
        return data["summary"] if data["state"] == "ready" else None

    summary, ingestion_ms = time_ms(lambda: wait_until(engine, ready))
    measurements = {
        "size": size, "records": summary["records"], "orders": summary["orders"], "seed": 42,
        "ingestion_ms": round(ingestion_ms, 2),
        "rows_per_second": round(summary["records"] / (ingestion_ms / 1000), 2),
        "reconciliation_query_ms": median_ms(lambda: run(engine, "reconciliation", dataset_id)),
        "rolling_query_ms": median_ms(lambda: run(engine, "rolling", dataset_id)),
    }
    if run_models:
        training = client.post(f"/api/models/train/{dataset_id}").json()
        result = wait_until(engine, lambda: next(
            (row["result"] for row in client.get("/api/models/evaluations").json() if row["id"] == training["id"]), None))
        measurements["evaluation"] = {
            "training_ms": result["training_ms"], "inference_ms_per_record": result["inference_ms_per_record"],
            "training_rows": result["training_rows"], "held_out_cases": result["clean_test_rows"] + result["injected_test_rows"],
            "models": {key: {field: model[field] for field in (
                "precision", "recall", "f1", "pr_auc_average_precision", "false_positive_rate")}
                       for key, model in result["models"].items()},
        }

    with engine.connect() as connection:
        customer = connection.scalar(select(orders.c.customer_id).where(
            orders.c.dataset_id == dataset_id).offset(500).limit(1))
        args = {"ds": dataset_id, "cust": customer}
        for mode in ("indexed", "scan"):
            with connection.begin_nested():
                if engine.dialect.name == "sqlite":
                    shortcut = "INDEXED BY ix_orders_customer" if mode == "indexed" else "NOT INDEXED"
                else:
                    shortcut = ""
                    index = "on" if mode == "indexed" else "off"
                    connection.exec_driver_sql(f"SET LOCAL enable_indexscan = {index}")
                    connection.exec_driver_sql(f"SET LOCAL enable_indexonlyscan = {index}")
                    connection.exec_driver_sql(f"SET LOCAL enable_bitmapscan = {index}")
                    connection.exec_driver_sql(f"SET LOCAL enable_seqscan = {'off' if index == 'on' else 'on'}")
                sql = f"SELECT count(*) FROM orders {shortcut} WHERE dataset_id=:ds AND customer_id=:cust"
                clause = "EXPLAIN QUERY PLAN " if engine.dialect.name == "sqlite" else "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "
                plan = connection.execute(text(clause + sql), args).all()
                measurements[f"customer_lookup_{mode}_ms"] = median_ms(
                    lambda: connection.scalar(text(sql), args))
                measurements[f"customer_lookup_{mode}_plan"] = (
                    [row[-1] for row in plan] if engine.dialect.name == "sqlite" else plan[0][0][0]["Plan"])
        retrieval = "pgvector" if engine.dialect.name == "postgresql" else "numpy_cosine"
        measurements[f"{retrieval}_query_ms"] = median_ms(lambda: search(connection, "Duplicate settlement retry", 5))

    sim_id = client.post("/api/simulations", json={
        "dataset_id": dataset_id, "failures": ["duplicate_transactions"], "percentage": 3,
    }).json()["id"]

    def state(expected):
        response = client.get(f"/api/simulations/{sim_id}").json()
        return response if response["state"] == expected else None

    incident, elapsed = time_ms(lambda: wait_until(engine, lambda: state("active")))
    evidence = client.get(f"/api/incidents/{sim_id}/evidence").json()
    captures = [item["detail"]["capture_ms"] for item in evidence["timeline"] if item["kind"] == "wal_changes_captured"]
    preview = client.post(f"/api/recovery/{sim_id}/preview").json()
    assert client.post(f"/api/recovery/{sim_id}/execute", json={"preview_id": preview["preview_id"], "approved": True}).status_code == 202
    recovered, recovery_ms = time_ms(lambda: wait_until(engine, lambda: state("recovered")))
    assert recovered["verification"]["reconciled"]
    measurements.update(affected_orders=incident["impact"]["affected_orders"],
                        injection_and_propagation_ms=round(elapsed, 2),
                        injection_to_detection_ms=evidence["detection_latency_ms"],
                        wal_capture_ms=captures[0] if captures else None,
                        recovery_ms=round(recovery_ms, 2))
    return measurements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", choices=["small", "medium", "large"], default=["small", "medium"])
    parser.add_argument("--postgres", action="store_true", help="Use DATABASE_URL and separately running CDC")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="datadna-benchmark-") as folder:
        root = Path(folder)
        os.environ["ARTIFACT_DIR"] = str(root / "models")
        sqlite = root / "benchmark.sqlite"
        url = os.environ["DATABASE_URL"] if args.postgres else f"sqlite:///{sqlite}"
        engine = make_engine(url)
        with TestClient(create_app(engine, run_local_worker=False)) as client:
            results = [exercise(client, engine, size, size == "small") for size in args.sizes]
        engine.dispose()
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 if platform.system() == "Darwin" else 1)
        result = dict(host=host(), engine=engine.dialect.name, validation="in-process test client and durable queue",
                      peak_process_rss_mib=round(rss / 1024, 2),
                      final_database_mib=round(sqlite.stat().st_size / 2 ** 20, 2) if sqlite.exists() else None,
                      results=results)
        rendered = json.dumps(result, indent=2) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered)
        print(rendered)


if __name__ == "__main__":
    main()
