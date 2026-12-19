"""Transactional PostgreSQL queue processing with retry and failure recovery."""
import logging
import os
import time
from datetime import timedelta

from sqlalchemy import func, select, text, update

from datadna.db import changes, datasets, evaluations, jobs, make_engine, now, orders, simulations, workers
from datadna.enterprise import generate
from datadna.failures import apply_simulation
from datadna.learning import evaluate
from datadna.lineage import propagate
from datadna.recovery import execute
from datadna.workflow import lock_simulation, record, write_transaction

logger = logging.getLogger("datadna")
MAX_ATTEMPTS = 3


def dispatch(connection, job):
    operation, subject = job["operation"], job["subject"]
    if operation in ("generate", "train"):
        ds = connection.execute(select(datasets).where(datasets.c.id == subject)).mappings().one()
        if operation == "generate":
            result = generate(connection, subject, ds["size"], ds["seed"])
            record(connection, "baseline_ready", dataset_id=subject, records=result["records"])
        else:
            ids = list(connection.scalars(select(orders.c.order_id).where(orders.c.dataset_id == subject)
                                          .order_by(orders.c.order_id)))
            result = evaluate(connection, subject, job["id"], ds["seed"], ids)
            connection.execute(evaluations.insert().values(id=job["id"], result=result))
            record(connection, "evaluation_ready", dataset_id=subject, artifact_id=job["id"])
        return True
    simulation = lock_simulation(connection, subject)
    if simulation["state"] == "paused":
        return False
    if operation == "inject":
        apply_simulation(connection, simulation)
    elif operation.startswith("propagate"):
        propagate(connection, simulation, int(operation.removeprefix("propagate")))
    elif operation == "recover":
        execute(connection, simulation, simulation["config"]["approved_preview"])
    else:
        raise ValueError(f"Unknown queue operation {operation}")
    return True


def run_one(engine):
    with write_transaction(engine) as connection:
        job = connection.execute(select(jobs).where(jobs.c.state == "queued",
                                                   jobs.c.available_at <= now())
                                 .order_by(jobs.c.available_at, jobs.c.id).limit(1)
                                 .with_for_update(skip_locked=True)).mappings().one_or_none()
        if job is None:
            return False
        change = update(jobs).where(jobs.c.id == job["id"])
        attempts = job["attempts"] + 1
        try:
            with connection.begin_nested():
                done = dispatch(connection, job)
        except Exception as error:
            logger.exception("Job %s failed on attempt %d", job["id"], attempts)
            message = str(error)[:500]
            failed = attempts >= MAX_ATTEMPTS
            connection.execute(change.values(attempts=attempts, error=message,
                               state="failed" if failed else "queued",
                               available_at=now() + timedelta(seconds=2 ** attempts)))
            if failed and job["operation"] == "generate":
                connection.execute(update(datasets).where(datasets.c.id == job["subject"]).values(state="failed"))
            elif failed and job["operation"] != "train":
                state = "active" if job["operation"] == "recover" else "failed"
                connection.execute(update(simulations).where(simulations.c.id == job["subject"])
                                   .values(state=state, error=message, updated_at=now()))
            sid = None if job["operation"] in ("generate", "train") else job["subject"]
            record(connection, "job_failed" if failed else "job_retry", sid,
                   operation=job["operation"], attempts=attempts)
        else:
            if done:
                connection.execute(change.values(state="complete", attempts=attempts, error=None))
            else:
                connection.execute(change.values(available_at=now() + timedelta(seconds=1)))
        return True


def heartbeat(engine, identity):
    with write_transaction(engine) as connection:
        if connection.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        connection.execute(insert(workers).values(id=identity, seen_at=now()).on_conflict_do_update(
            index_elements=["id"], set_={"seen_at": now()}))
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_logical_emit_message(true, 'datadna_heartbeat', '')"))
            connection.execute(text("""
               INSERT INTO system_samples(queue_depth,events_per_minute,wal_lag_bytes)
               SELECT (SELECT count(*) FROM jobs WHERE state='queued'),
                 (SELECT count(*) FROM change_events WHERE created_at >= now() - interval '1 minute'),
                 (SELECT pg_wal_lsn_diff(pg_current_wal_lsn(),confirmed_flush_lsn)::bigint
                  FROM pg_replication_slots WHERE slot_name='datadna_slot')
            """))


def monitor(connection):
    counts = dict(connection.execute(select(jobs.c.state, func.count()).group_by(jobs.c.state)).all())
    throughput = connection.scalar(select(func.count()).select_from(changes).where(
        changes.c.created_at >= now() - timedelta(minutes=1)))
    heartbeat_count = connection.scalar(select(func.count()).select_from(workers).where(
        workers.c.seen_at >= now() - timedelta(seconds=30)))
    wal = None
    if connection.dialect.name == "postgresql":
        wal = connection.execute(text("""
           SELECT active,pg_wal_lsn_diff(pg_current_wal_lsn(),confirmed_flush_lsn)::bigint AS lag_bytes,
                  confirmed_flush_lsn::text AS checkpoint
           FROM pg_replication_slots WHERE slot_name='datadna_slot'
        """)).mappings().one_or_none()
    return dict(database=connection.dialect.name, transport="PostgreSQL WAL" if connection.dialect.name == "postgresql"
                else "Development outbox", queue=counts, events_per_minute=throughput, active_workers=heartbeat_count,
                wal=dict(wal) if wal else None)


def serve(engine, identity=None):
    identity = identity or f"worker-{os.getpid()}"
    refresh = 0
    while True:
        try:
            if time.monotonic() >= refresh:
                heartbeat(engine, identity)
                refresh = time.monotonic() + 8
            if not run_one(engine):
                time.sleep(.25)
        except Exception:
            logger.exception("Worker loop will retry")
            time.sleep(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    serve(make_engine())
