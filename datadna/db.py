"""Database connections and shared schema for the laboratory."""
import os
from datetime import UTC, datetime

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Column, DateTime, ForeignKey, ForeignKeyConstraint,
    Index, Integer, MetaData, String, Table, Text, UniqueConstraint, create_engine, event,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
document = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")


def now():
    return datetime.now(UTC)


def timestamp(name):
    return Column(name, DateTime(timezone=True), nullable=False, default=now)


def key(name="id"):
    return Column(name, String(40), primary_key=True)


def dataset_key(primary=False):
    return Column("dataset_id", ForeignKey("datasets.id"), primary_key=primary, nullable=False)


def simulation_key(primary=False):
    return Column("simulation_id", ForeignKey("simulations.id"), primary_key=primary, nullable=False)


datasets = Table(
    "datasets", metadata, key(), Column("size", String(12), nullable=False),
    Column("seed", Integer, nullable=False), Column("state", String(20), nullable=False),
    Column("summary", document), timestamp("created_at"),
)
entities = Table(
    "entities", metadata, dataset_key(True), key("kind"), key("entity_id"),
    Column("label", Text, nullable=False), Column("payload", document, nullable=False),
)
orders = Table(
    "orders", metadata, dataset_key(True), key("order_id"),
    Column("customer_id", String(40), nullable=False),
    Column("product_id", String(40), nullable=False),
    Column("warehouse_id", String(40), nullable=False),
    Column("customer_kind", String(40), nullable=False, server_default="customers"),
    Column("product_kind", String(40), nullable=False, server_default="products"),
    Column("warehouse_kind", String(40), nullable=False, server_default="warehouses"),
    Column("region", String(24), nullable=False),
    Column("amount_cents", Integer, nullable=False),
    Column("quantity", Integer, nullable=False), timestamp("ordered_at"),
    Column("payload", document, nullable=False),
    CheckConstraint("amount_cents > 0 AND quantity > 0"),
    CheckConstraint("customer_kind = 'customers' AND product_kind = 'products' AND warehouse_kind = 'warehouses'"),
    *[
        ForeignKeyConstraint(["dataset_id", f"{kind}_kind", f"{kind}_id"],
                             ["entities.dataset_id", "entities.kind", "entities.entity_id"])
        for kind in ("customer", "product", "warehouse")
    ],
)
facts = Table(
    "facts", metadata, dataset_key(True), key("kind"), key("order_id"),
    Column("amount_cents", Integer, nullable=False),
    timestamp("occurred_at"), Column("payload", document, nullable=False),
    ForeignKeyConstraint(["dataset_id", "order_id"], ["orders.dataset_id", "orders.order_id"]),
)
nodes = Table("nodes", metadata, key(), Column("label", Text, nullable=False),
              Column("category", String(20), nullable=False), Column("critical", Boolean, nullable=False))
edges = Table("edges", metadata, Column("source", ForeignKey("nodes.id"), primary_key=True),
              Column("target", ForeignKey("nodes.id"), primary_key=True),
              CheckConstraint("source <> target"))
simulations = Table(
    "simulations", metadata, key(), dataset_key(), Column("state", String(20), nullable=False),
    Column("config", document, nullable=False), Column("impact", document),
    Column("verification", document), Column("error", Text), timestamp("created_at"), timestamp("updated_at"),
)
sandbox = Table(
    "sandbox_changes", metadata, simulation_key(True), key("change_id"),
    Column("source", ForeignKey("nodes.id"), nullable=False), Column("order_id", String(40), nullable=False),
    Column("before", document, nullable=False), Column("after", document, nullable=False),
    timestamp("created_at"),
)
projections = Table(
    "projections", metadata, simulation_key(True), key("change_id"),
    Column("node", ForeignKey("nodes.id"), primary_key=True),
    Column("depth", Integer, nullable=False), Column("order_id", String(40), nullable=False),
    Column("before", document, nullable=False), Column("after", document, nullable=False),
    Column("path", document, nullable=False),
)
findings = Table(
    "findings", metadata, simulation_key(True), key("change_id"),
    Column("node", ForeignKey("nodes.id"), nullable=False),
    Column("evidence", document, nullable=False), timestamp("detected_at"),
)
labels = Table("injection_labels", metadata, simulation_key(True), key("change_id"),
               key("failure"))
activity = Table(
    "activity", metadata, Column("id", Integer, primary_key=True, autoincrement=True),
    Column("simulation_id", ForeignKey("simulations.id")), timestamp("created_at"),
    Column("kind", String(40), nullable=False), Column("detail", document, nullable=False),
)
changes = Table(
    "change_events", metadata, key(), simulation_key(),
    Column("operation", String(8), nullable=False), Column("position", String(40)),
    Column("payload", document, nullable=False), timestamp("created_at"),
)
jobs = Table(
    "jobs", metadata, key(), Column("operation", String(24), nullable=False),
    Column("subject", String(40), nullable=False),
    Column("state", String(16), nullable=False, server_default="queued"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("error", Text), timestamp("available_at"), timestamp("created_at"),
)
previews = Table(
    "recovery_previews", metadata, key(), simulation_key(), Column("digest", String(64), nullable=False),
    Column("plan", document, nullable=False), timestamp("created_at"),
)
history = Table(
    "incident_history", metadata, key(), Column("title", Text, nullable=False),
    Column("description", Text, nullable=False), Column("resolution", Text, nullable=False),
    Column("embedding", document, nullable=False),
)
workers = Table("worker_heartbeats", metadata, key(), timestamp("seen_at"))
evaluations = Table("evaluations", metadata, key(), Column("result", document, nullable=False),
                    timestamp("created_at"))

Index("ix_facts_kind_time", facts.c.dataset_id, facts.c.kind, facts.c.occurred_at)
Index("ix_orders_customer", orders.c.dataset_id, orders.c.customer_id)
Index("ix_jobs_available", jobs.c.state, jobs.c.available_at)
Index("ix_activity_simulation", activity.c.simulation_id, activity.c.id)
Index("ix_changes_simulation", changes.c.simulation_id, changes.c.created_at)
Index("ix_projections_system", projections.c.simulation_id, projections.c.node)
UniqueConstraint(jobs.c.operation, jobs.c.subject)


def make_engine(url=None):
    url = url or os.getenv("DATABASE_URL", "sqlite:///datadna.sqlite")
    options = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        options["connect_args"] = {"timeout": 30, "check_same_thread": False}
    engine = create_engine(url, **options)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def configure(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()
    return engine


def initialize_local(engine):
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as connection:
        metadata.create_all(connection)
        for table in ("activity", "injection_labels"):
            for operation in ("UPDATE", "DELETE"):
                connection.exec_driver_sql(
                    f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation.lower()} "
                    f"BEFORE {operation} ON {table} BEGIN "
                    "SELECT RAISE(ABORT, 'DataDNA audit entries are append-only'); END"
                )
