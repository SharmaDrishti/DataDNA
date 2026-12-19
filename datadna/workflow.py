"""Durable laboratory workflow primitives."""
import json
import logging
from contextlib import contextmanager
from uuid import uuid4

from sqlalchemy import insert, select, text

from datadna.db import activity, jobs, simulations

logger = logging.getLogger("datadna")


def identifier():
    return uuid4().hex


@contextmanager
def write_transaction(engine):
    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        yield connection


def record(connection, kind, simulation_id=None, **detail):
    if connection.dialect.name == "postgresql":
        # Sequence order must follow commit order for WebSocket cursor replay.
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(912833)")
    connection.execute(insert(activity).values(kind=kind, simulation_id=simulation_id, detail=detail))
    logger.info(json.dumps({"event": kind, "simulation_id": simulation_id, **detail}, default=str))
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_notify('datadna_live', :msg)"), {"msg": kind})


def enqueue(connection, operation, subject, *, idempotent=False):
    row = dict(id=identifier(), operation=operation, subject=subject)
    if idempotent:
        if connection.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as insert_once
        else:
            from sqlalchemy.dialects.sqlite import insert as insert_once
        statement = insert_once(jobs).on_conflict_do_nothing(index_elements=["operation", "subject"])
    else:
        statement = insert(jobs)
    connection.execute(statement.values(**row))
    return row["id"]


def lock_simulation(connection, simulation_id):
    return connection.execute(select(simulations).where(simulations.c.id == simulation_id)
                              .with_for_update()).mappings().one_or_none()
