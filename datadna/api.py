"""FastAPI surfaces for the resilience laboratory."""
import asyncio
import logging
import os
import threading
from collections import defaultdict
from contextlib import asynccontextmanager, closing, suppress
from time import perf_counter
from typing import Annotated, Literal

import psycopg2
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from sqlalchemy import Text, cast, func, select, text, update

from datadna import explorer
from datadna.contracts import SCENARIOS, DatasetRequest, RecoveryRequest, SimulationRequest
from datadna.db import (
    activity, changes, datasets, edges, evaluations, findings, initialize_local,
    jobs, make_engine, nodes, now, orders, previews, projections, simulations,
)
from datadna.enterprise import NODES, seed_topology
from datadna.knowledge import search, seed
from datadna.lineage import traverse
from datadna.recovery import Conflict, incident_title, preview
from datadna.worker import heartbeat, monitor, run_one
from datadna.workflow import enqueue, identifier, lock_simulation, record, write_transaction

logger = logging.getLogger("datadna")
PageSize = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100000)]


def as_dict(row):
    return dict(row) if row is not None else None


def require(row, item):
    if row is None:
        raise HTTPException(404, f"{item} was not found")
    return row


def fetch(connection, table, identity):
    return require(connection.execute(select(table).where(table.c.id == identity)).mappings().one_or_none(),
                   table.name.replace("_", " ").rstrip("s").capitalize())


def list_rows(connection, statement):
    return [dict(row) for row in connection.execute(statement).mappings()]


def current_incident(row):
    if row is None:
        return None
    return dict(row, title=incident_title(row))


def initialize(engine):
    initialize_local(engine)
    with write_transaction(engine) as connection:
        if engine.dialect.name == "postgresql":
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(912831)")
        seed_topology(connection)
        seed(connection)


async def local_worker(engine):
    last_heartbeat = 0
    while True:
        try:
            if perf_counter() - last_heartbeat > 8:
                await asyncio.to_thread(heartbeat, engine, "local-worker")
                last_heartbeat = perf_counter()
            if not await asyncio.to_thread(run_one, engine):
                await asyncio.sleep(.25)
        except Exception:
            logger.exception("Local worker will retry")
            await asyncio.sleep(2)


def notify_loop(engine, loop, signal, stop):
    import select as io

    dsn = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    while not stop.is_set():
        try:
            with closing(psycopg2.connect(dsn, connect_timeout=3)) as connection:
                connection.autocommit = True
                with connection.cursor() as cursor:
                    cursor.execute("LISTEN datadna_live")
                while not stop.is_set():
                    if io.select([connection], [], [], 1)[0]:
                        connection.poll()
                        connection.notifies.clear()
                        loop.call_soon_threadsafe(signal.set)
        except (OSError, psycopg2.Error, RuntimeError):
            stop.wait(1)


def create_app(engine=None, *, run_local_worker=True):
    engine = engine or make_engine()
    request_stats = defaultdict(float)
    recent = asyncio.Event()

    @asynccontextmanager
    async def lifespan(_):
        await asyncio.to_thread(initialize, engine)
        worker = None
        stop = threading.Event()
        listener = None
        if engine.dialect.name == "sqlite" and run_local_worker:
            worker = asyncio.create_task(local_worker(engine))
        elif engine.dialect.name == "postgresql":
            listener = asyncio.create_task(asyncio.to_thread(
                notify_loop, engine, asyncio.get_running_loop(), recent, stop))
        try:
            yield
        finally:
            stop.set()
            if worker:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
            if listener:
                await listener

    app = FastAPI(title="DataDNA", version="0.1.0", description="Enterprise data resilience laboratory", lifespan=lifespan)

    @app.middleware("http")
    async def measured_request(request, call_next):
        start = perf_counter()
        response = await call_next(request)
        if request.url.path.startswith("/api/") and request.url.path not in ("/api/health", "/api/monitoring"):
            request_stats["count"] += 1
            request_stats["latency_ms_total"] += (perf_counter() - start) * 1000
            request_stats["errors"] += response.status_code >= 500
        return response

    @app.get("/api/health", tags=["System"])
    def health():
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok", "database": engine.dialect.name}

    @app.get("/api/scenarios", tags=["Simulations"])
    def scenarios():
        return [{"id": kind.value, "name": title, "target": target} for kind, (title, target) in SCENARIOS.items()]

    @app.get("/api/datasets", tags=["Datasets"])
    def get_datasets(limit: PageSize = 25, offset: Offset = 0):
        with engine.connect() as connection:
            return list_rows(connection, select(datasets).order_by(datasets.c.created_at.desc()).limit(limit).offset(offset))

    def schedule_dataset(connection, size, random_seed):
        dataset_id = identifier()
        connection.execute(datasets.insert().values(id=dataset_id, size=size, seed=random_seed, state="queued"))
        enqueue(connection, "generate", dataset_id)
        record(connection, "baseline_queued", dataset_id=dataset_id, size=size)
        return dataset_id

    @app.post("/api/datasets", status_code=202, tags=["Datasets"])
    def post_dataset(request: DatasetRequest):
        with write_transaction(engine) as connection:
            return {"id": schedule_dataset(connection, request.size, request.seed), "state": "queued"}

    @app.get("/api/datasets/{dataset_id}", tags=["Datasets"])
    def get_dataset(dataset_id: str):
        with engine.connect() as connection:
            return dict(fetch(connection, datasets, dataset_id))

    @app.post("/api/demo/baseline", status_code=202, tags=["Demo"])
    def demo_baseline():
        with write_transaction(engine) as connection:
            if connection.dialect.name == "postgresql":
                connection.exec_driver_sql("SELECT pg_advisory_xact_lock(912832)")
            existing = connection.execute(select(datasets.c.id, datasets.c.state).where(
                datasets.c.size == "small", datasets.c.seed == 42, datasets.c.state.in_(("ready", "queued")),
            ).order_by(datasets.c.created_at).limit(1)).mappings().one_or_none()
            return dict(existing) if existing else {"id": schedule_dataset(connection, "small", 42), "state": "queued"}

    def schedule_simulation(connection, payload):
        dataset = fetch(connection, datasets, payload.dataset_id)
        if dataset["state"] != "ready":
            raise HTTPException(409, "The selected baseline is still being prepared")
        sid = identifier()
        config = payload.model_dump(mode="json")
        connection.execute(simulations.insert().values(id=sid, dataset_id=payload.dataset_id, config=config, state="queued"))
        enqueue(connection, "inject", sid)
        record(connection, "simulation_queued", sid, failures=config["failures"])
        return {"id": sid, "state": "queued"}

    @app.post("/api/simulations", status_code=202, tags=["Simulations"])
    def post_simulation(request: SimulationRequest):
        with write_transaction(engine) as connection:
            return schedule_simulation(connection, request)

    @app.get("/api/incidents", tags=["Incidents"])
    @app.get("/api/simulations", tags=["Simulations"])
    def get_simulations(limit: PageSize = 40, offset: Offset = 0):
        with engine.connect() as connection:
            return [current_incident(row) for row in list_rows(connection, select(simulations)
                    .order_by(simulations.c.created_at.desc()).limit(limit).offset(offset))]

    @app.get("/api/simulations/{sid}", tags=["Simulations"])
    def get_simulation(sid: str):
        with engine.connect() as connection:
            return current_incident(fetch(connection, simulations, sid))

    @app.post("/api/simulations/{sid}/{action}", status_code=202, tags=["Simulations"])
    def control(sid: str, action: Literal["pause", "resume", "replay", "reset"]):
        with write_transaction(engine) as connection:
            simulation = require(lock_simulation(connection, sid), "Simulation")
            state, config = simulation["state"], dict(simulation["config"])
            if action == "replay":
                return schedule_simulation(connection, SimulationRequest.model_validate(config))
            if action == "reset":
                # Reset creates a fresh reproducible run with no modifications until executed.
                new_id = identifier()
                connection.execute(simulations.insert().values(id=new_id, dataset_id=simulation["dataset_id"],
                                     config=SimulationRequest.model_validate(config).model_dump(mode="json"), state="draft"))
                record(connection, "sandbox_reset", new_id, prior_simulation=sid)
                return {"id": new_id, "state": "draft"}
            if action == "pause" and state in ("queued", "awaiting_change", "propagating"):
                config["resume_state"], state = state, "paused"
            elif action == "resume" and state == "paused":
                state = config.pop("resume_state")
            elif action == "resume" and state == "draft":
                state = "queued"
                enqueue(connection, "inject", sid)
            else:
                raise HTTPException(409, "Action is unavailable in this simulation state")
            connection.execute(update(simulations).where(simulations.c.id == sid)
                               .values(state=state, config=config, updated_at=now()))
            record(connection, "simulation_" + state, sid)
            return {"id": sid, "state": state}

    @app.get("/api/lineage", tags=["Lineage"])
    def lineage(sid: str | None = None, root: str | None = None,
                direction: Literal["upstream", "downstream"] = "downstream",
                depth: Annotated[int, Query(ge=0, le=8)] = 8):
        with engine.connect() as connection:
            topology = list_rows(connection, select(nodes))
            links = list_rows(connection, select(edges))
            path = traverse(connection, root, direction, depth) if root else []
            if root and not path:
                raise HTTPException(404, "Lineage node was not found")
            counts = {}
            incident = fetch(connection, simulations, sid) if sid else None
            if incident:
                if incident["state"] == "recovered":
                    counts = incident["impact"]["system_records"]
                else:
                    counts = dict(connection.execute(select(projections.c.node, func.count(func.distinct(projections.c.order_id)))
                                  .where(projections.c.simulation_id == sid).group_by(projections.c.node)).all())
            for node in topology:
                node["records"] = counts.get(node["id"], 0)
                node["status"] = ("healthy" if not node["records"] else
                    {"recovered": "recovered", "recovering": "recovering", "propagating": "degraded"}.get(
                        incident["state"], "corrupted"))
            return {"nodes": topology, "edges": links, "traversal": path}

    @app.get("/api/lineage/{sid}/projections", tags=["Lineage"])
    def lineage_projections(sid: str, node: str | None = None, limit: PageSize = 20, offset: Offset = 0):
        with engine.connect() as connection:
            fetch(connection, simulations, sid)
            query = select(projections).where(projections.c.simulation_id == sid)
            if node:
                fetch(connection, nodes, node)
                query = query.where(projections.c.node == node)
            return list_rows(connection, query.order_by(projections.c.depth, projections.c.change_id).limit(limit).offset(offset))

    @app.get("/api/incidents/{sid}/evidence", tags=["Incidents"])
    def evidence(sid: str):
        with engine.connect() as connection:
            simulation = fetch(connection, simulations, sid)
            journal = list_rows(connection, select(activity).where(activity.c.simulation_id == sid)
                                .order_by(activity.c.id).limit(100))
            roots = sorted({SCENARIOS[kind][1] for kind in simulation["config"]["failures"]})
            wal = connection.scalar(select(func.count()).select_from(changes)
                                    .where(changes.c.simulation_id == sid, changes.c.position.is_not(None),
                                           changes.c.operation == "INSERT"))
            alert = next((entry for entry in journal if entry["kind"] == "anomalies_assessed"), None)
            injected = next((entry for entry in journal if entry["kind"] == "failure_injected"), None)
            first_change = connection.execute(select(changes.c.position, changes.c.operation, changes.c.created_at)
                                               .where(changes.c.simulation_id == sid).order_by(changes.c.created_at).limit(1)).mappings().one_or_none()
            observed = connection.execute(select(findings.c.node, func.min(findings.c.detected_at),
                                                 func.count()).where(findings.c.simulation_id == sid)
                                          .group_by(findings.c.node)).all()
            candidate_nodes = {node for node, _, _ in observed}
            upstream_candidates = [
                (node, detected, count) for node, detected, count in observed
                if not any(path["depth"] and path["node"] in candidate_nodes
                           for path in traverse(connection, node, "upstream"))
            ]
            ranked_candidates = sorted(upstream_candidates, key=lambda item: (item[1], -item[2], item[0]))
            inferred = ranked_candidates[0][0] if len(ranked_candidates) == 1 and first_change else None
            return {"title": incident_title(simulation), "timeline": journal, "root_nodes": roots,
                    "classification": "experimentally_verified" if injected else "configured",
                    "inferred_root": inferred,
                    "inference_basis": [{"system": node, "first_detection": detected, "findings": count}
                                        for node, detected, count in ranked_candidates],
                    "wal_inserts": wal, "first_change": as_dict(first_change),
                    "detection_latency_ms": round((alert["created_at"] - injected["created_at"]).total_seconds() * 1000, 2)
                    if alert and injected and alert["detail"]["detected_records"] else None,
                    "similar": search(connection, incident_title(simulation), exclude=sid)}

    @app.get("/api/incidents/{sid}/changes", tags=["Incidents"])
    def incidents_change_feed(sid: str, limit: PageSize = 30, offset: Offset = 0):
        with engine.connect() as connection:
            fetch(connection, simulations, sid)
            return list_rows(connection, select(changes).where(changes.c.simulation_id == sid)
                             .order_by(changes.c.created_at, changes.c.id).limit(limit).offset(offset))

    @app.get("/api/incidents/{sid}/impact", tags=["Incidents"])
    def impact(sid: str):
        with engine.connect() as connection:
            return fetch(connection, simulations, sid)["impact"]

    @app.get("/api/incidents/{sid}/anomalies", tags=["ML"])
    def anomalies(sid: str, limit: PageSize = 40, offset: Offset = 0):
        with engine.connect() as connection:
            fetch(connection, simulations, sid)
            return list_rows(connection, select(findings).where(findings.c.simulation_id == sid)
                             .order_by(findings.c.change_id).limit(limit).offset(offset))

    @app.get("/api/incidents/{sid}/rolling", tags=["ML"])
    def incident_rolling(sid: str):
        with engine.connect() as connection:
            simulation = fetch(connection, simulations, sid)
            return explorer.rolling_activity(connection, simulation["dataset_id"], sid)

    @app.get("/api/knowledge", tags=["Incidents"])
    def knowledge(q: Annotated[str, Query(min_length=1, max_length=300)], limit: PageSize = 10,
                  mode: Literal["similarity", "text"] = "similarity"):
        with engine.connect() as connection:
            return search(connection, q, limit, mode)

    @app.post("/api/recovery/{sid}/preview", tags=["Recovery"])
    def recovery_preview(sid: str):
        with write_transaction(engine) as connection:
            try:
                return preview(connection, require(lock_simulation(connection, sid), "Simulation"))
            except Conflict as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.post("/api/recovery/{sid}/execute", status_code=202, tags=["Recovery"])
    def recovery_execute(sid: str, request: RecoveryRequest):
        with write_transaction(engine) as connection:
            simulation = require(lock_simulation(connection, sid), "Simulation")
            if simulation["state"] in ("recovering", "recovered") and simulation["config"].get("approved_preview") == request.preview_id:
                return {"id": sid, "state": simulation["state"]}
            if simulation["state"] != "active":
                raise HTTPException(409, "Recovery requires an active incident")
            token = fetch(connection, previews, request.preview_id)
            if token["simulation_id"] != sid:
                raise HTTPException(409, "Preview belongs to a different simulation")
            config = dict(simulation["config"], approved_preview=request.preview_id)
            connection.execute(update(simulations).where(simulations.c.id == sid)
                               .values(state="recovering", config=config, updated_at=now(), error=None))
            existing = connection.scalar(select(jobs.c.id).where(jobs.c.subject == sid, jobs.c.operation == "recover"))
            if existing:
                connection.execute(update(jobs).where(jobs.c.id == existing)
                                   .values(state="queued", available_at=now(), attempts=0, error=None))
            else:
                enqueue(connection, "recover", sid)
            record(connection, "recovery_approved", sid, preview_id=request.preview_id)
            return {"id": sid, "state": "recovering"}

    @app.post("/api/models/train/{dataset_id}", status_code=202, tags=["ML"])
    def train(dataset_id: str):
        with write_transaction(engine) as connection:
            if fetch(connection, datasets, dataset_id)["state"] != "ready":
                raise HTTPException(409, "A validated baseline is required")
            enqueue(connection, "train", dataset_id, idempotent=True)
            return dict(connection.execute(select(jobs.c.id, jobs.c.state, jobs.c.error)
                        .where(jobs.c.subject == dataset_id, jobs.c.operation == "train")).mappings().one())

    @app.get("/api/jobs/{job_id}", tags=["System"])
    def get_job(job_id: str):
        with engine.connect() as connection:
            return dict(fetch(connection, jobs, job_id))

    @app.get("/api/models/evaluations", tags=["ML"])
    def model_evaluations(limit: PageSize = 5):
        with engine.connect() as connection:
            return list_rows(connection, select(evaluations).order_by(evaluations.c.created_at.desc()).limit(limit))

    @app.get("/api/sql", tags=["Database"])
    def sql_catalog():
        return explorer.list_queries(engine)

    @app.get("/api/sql/{query_id}", tags=["Database"])
    def sql_run(query_id: str, dataset_id: str | None = None, q: Annotated[str, Query(max_length=100)] = "Morgan"):
        if query_id not in explorer.QUERIES:
            raise HTTPException(404, "Query was not found")
        if engine.dialect.name == "sqlite" and query_id not in explorer.LOCAL_QUERIES:
            raise HTTPException(409, "This query requires the PostgreSQL profile")
        return explorer.run(engine, query_id, dataset_id, q)

    @app.get("/api/overview", tags=["System"])
    def overview(dataset_id: str | None = None):
        with engine.connect() as connection:
            catalog = select(datasets).where(datasets.c.state == "ready")
            if dataset_id:
                catalog = catalog.where(datasets.c.id == dataset_id)
            dataset = connection.execute(catalog.order_by(datasets.c.created_at.desc()).limit(1)).mappings().one_or_none()
            active = list_rows(connection, select(simulations).where(simulations.c.state.in_(("active", "recovering")))
                               .order_by(simulations.c.created_at.desc()))
            if dataset:
                active = [row for row in active if row["dataset_id"] == dataset["id"]]
            timeline = list_rows(connection, select(activity).order_by(activity.c.id.desc()).limit(12))
            trend = []
            if dataset:
                day = func.substr(cast(orders.c.ordered_at, Text), 1, 10)
                if engine.dialect.name == "postgresql":
                    day = func.to_char(orders.c.ordered_at, "YYYY-MM-DD")
                trend = list_rows(connection, select(day.label("day"), func.count().label("orders"),
                                  func.sum(orders.c.amount_cents).label("revenue_cents"))
                                  .where(orders.c.dataset_id == dataset["id"]).group_by(day).order_by(day.desc()).limit(30))[::-1]
            reliability = min((r["impact"]["reliability_score"] for r in active if r["impact"]), default=100) if dataset else None
            latency = None
            lag_events = list_rows(connection, select(activity).where(activity.c.kind.in_(("anomalies_assessed", "failure_injected")))
                                   .order_by(activity.c.id.desc()).limit(50))
            first = {}
            for entry in reversed(lag_events):
                if entry["kind"] == "failure_injected":
                    first[entry["simulation_id"]] = entry["created_at"]
                elif entry["simulation_id"] in first and entry["detail"]["detected_records"]:
                    latency = round((entry["created_at"] - first[entry["simulation_id"]]).total_seconds() * 1000, 2)
            return {"dataset": as_dict(dataset), "health_score": reliability, "systems": len(NODES),
                    "active_incidents": len(active), "exposure_cents": sum(r["impact"]["simulated_exposure_cents"]
                        for r in active if r["impact"]), "trend": trend, "activity": timeline,
                    "detection_latency_ms": latency, "monitoring": monitor(connection)}

    def metrics_json():
        with engine.connect() as connection:
            result = monitor(connection)
            if engine.dialect.name == "postgresql":
                sample_rows = list_rows(connection, text(
                    "SELECT sampled_at,queue_depth,events_per_minute,wal_lag_bytes FROM system_samples "
                    "ORDER BY sampled_at DESC LIMIT 30"))[::-1]
            else:
                sample_rows = []
        count = request_stats["count"]
        return dict(result, api_requests=int(count), api_errors=int(request_stats["errors"]), samples=sample_rows,
                    api_latency_ms=round(request_stats["latency_ms_total"] / count, 3) if count else None)

    @app.get("/api/monitoring", tags=["System"])
    def get_monitoring():
        return metrics_json()

    @app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
    def prometheus():
        values = metrics_json()
        metrics = {
            "api_requests_total": ("counter", values["api_requests"]),
            "api_errors_total": ("counter", values["api_errors"]),
            "api_latency_milliseconds": ("gauge", values["api_latency_ms"] or 0),
            "queue_depth": ("gauge", values["queue"].get("queued", 0)),
            "events_per_minute": ("gauge", values["events_per_minute"]),
            "active_workers": ("gauge", values["active_workers"]),
        }
        if values["wal"]:
            metrics["wal_lag_bytes"] = ("gauge", values["wal"]["lag_bytes"])
        return "".join(f"# TYPE datadna_{key} {kind}\ndatadna_{key} {value}\n"
                       for key, (kind, value) in metrics.items())

    def live_event(cursor):
        with engine.connect() as connection:
            return list_rows(connection, select(activity).where(activity.c.id > cursor)
                             .order_by(activity.c.id).limit(100))

    @app.websocket("/api/live")
    async def live(socket: WebSocket):
        origin = socket.headers.get("origin")
        host = socket.headers.get("host", "")
        allowed_origin = os.getenv("DATADNA_ORIGIN")
        if origin and origin not in {f"http://{host}", f"https://{host}", allowed_origin}:
            await socket.close(code=1008)
            return
        await socket.accept()
        from fastapi.encoders import jsonable_encoder

        try:
            cursor = max(0, int(socket.query_params.get("after", "0")))
        except ValueError:
            await socket.close(code=1008)
            return
        try:
            while True:
                entries = await asyncio.to_thread(live_event, cursor)
                for row in entries:
                    await socket.send_json(jsonable_encoder(row))
                    cursor = row["id"]
                if len(entries) == 100:
                    continue
                try:
                    await asyncio.wait_for(recent.wait(), timeout=1)
                except TimeoutError:
                    await socket.send_json({"kind": "heartbeat"})
                else:
                    recent.clear()
        except (WebSocketDisconnect, OSError, RuntimeError):
            pass

    return app


app = create_app()
