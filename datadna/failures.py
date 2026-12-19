"""Controlled mutations over a clean commerce snapshot."""
import hashlib
from datetime import UTC, timedelta
from math import ceil

import numpy as np
from sqlalchemy import func, select, update

from datadna.contracts import SCENARIOS, Failure
from datadna.db import changes, facts, labels, now, orders, sandbox, simulations
from datadna.enterprise import bulk
from datadna.workflow import enqueue, record

SEVERITY = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def inject_payload(original, failure, severity):
    row = original.copy()
    multiplier = SEVERITY[severity]
    match Failure(failure):
        case Failure.duplicate:
            row["settlements"] = [*row["settlements"], row["settlements"][0].copy()]
            row["transaction_count"] = len(row["settlements"])
            row["payment_cents"] *= 2
        case Failure.null:
            row["customer_id"] = None
        case Failure.schema:
            row["schema_version"] = 2
            row["payment_total"] = row.pop("payment_cents")
        case Failure.currency:
            row["payment_cents"] *= 10 * multiplier
            row["currency"] = "EUR"
        case Failure.reference:
            row["product_id"] = "MISSING-PRODUCT"
        case Failure.timestamp:
            row["timestamp"] = "2099-12-31T23:59:00+00:00"
        case Failure.datatype:
            row["order_cents"] = "unknown"
        case Failure.drift:
            ratio = 1 + multiplier / 2
            row["payment_cents"] = round(row["payment_cents"] * ratio)
            row["order_cents"] = round(row["order_cents"] * ratio)
            row["price_cents"] = round(row["price_cents"] * ratio)
        case Failure.spike:
            copies = [dict(row["settlements"][0], transaction_ref=f"{row['order_id']}-burst-{i:02}")
                      for i in range(multiplier * 10)]
            row["settlements"] = [*row["settlements"], *copies]
            row["transaction_count"] = len(row["settlements"])
            row["payment_cents"] = row["order_cents"] * row["transaction_count"]
        case Failure.delay:
            row["pipeline_delay_minutes"] = multiplier * 240
        case Failure.customer:
            row["customer_id"] = "UNKNOWN-" + row["customer_id"]
        case Failure.price:
            row["price_cents"] *= multiplier + 2
            row["order_cents"] = row["price_cents"] * row["quantity"]
        case Failure.shipping:
            row.update(ship_region="Overseas", ship_lon=151.209, ship_lat=-33.869)
        case Failure.inventory:
            row["inventory_delta"] = 0
        case Failure.reconcile:
            row["payment_cents"] //= multiplier + 1
    return row


def snapshot(order, related):
    at = order["ordered_at"]
    at = at if at.tzinfo else at.replace(tzinfo=UTC)
    named = {row["kind"]: row for row in related}
    shipping = named["shipping"]["payload"]
    return {
        "order_id": order["order_id"], "customer_id": order["customer_id"],
        "product_id": order["product_id"], "warehouse_id": order["warehouse_id"], "region": order["region"],
        "order_cents": order["amount_cents"], "price_cents": order["payload"]["price_cents"],
        "payment_cents": named["payments"]["amount_cents"], "quantity": order["quantity"],
        "currency": "USD", "transaction_count": 1, "timestamp": at.isoformat(),
        "settlements": [{"transaction_ref": named["transactions"]["payload"]["transaction_ref"],
                         "amount_cents": named["transactions"]["amount_cents"]}],
        "inventory_delta": named["inventory"]["payload"]["quantity_delta"],
        "ship_region": shipping["region"], "ship_lon": shipping["lon"], "ship_lat": shipping["lat"],
        "ship_hours": shipping["hours"], "schema_version": 1,
        "pipeline_delay_minutes": named["pipeline"]["payload"]["delay_minutes"],
    }


def snapshots(connection, dataset_id, ids):
    for start in range(0, len(ids), 700):
        batch = ids[start:start + 700]
        parents = connection.execute(select(orders).where(
            orders.c.dataset_id == dataset_id, orders.c.order_id.in_(batch))).mappings()
        rows = {}
        for row in connection.execute(select(facts).where(
            facts.c.dataset_id == dataset_id, facts.c.order_id.in_(batch))).mappings():
            rows.setdefault(row["order_id"], []).append(row)
        for order in parents:
            yield snapshot(order, rows[order["order_id"]])


def eligible_ids(connection, dataset_id, minutes):
    end = connection.scalar(select(func.max(orders.c.ordered_at)).where(orders.c.dataset_id == dataset_id))
    return list(connection.scalars(select(orders.c.order_id).where(
        orders.c.dataset_id == dataset_id, orders.c.ordered_at >= end - timedelta(minutes=minutes)
    ).order_by(orders.c.order_id)))


def apply_simulation(connection, simulation):
    sid, dataset_id, config = simulation["id"], simulation["dataset_id"], simulation["config"]
    ids = eligible_ids(connection, dataset_id, config["duration_minutes"])
    limit = ceil(len(ids) * config["percentage"] / 100)
    rng = np.random.default_rng(config["seed"])
    ids = sorted(rng.choice(ids, limit, replace=False).tolist())
    mutations, truth = [], []
    for clean in snapshots(connection, dataset_id, ids):
        # Distinct source overlays preserve separate evidence for simultaneous failures.
        grouped = {}
        for failure in sorted(map(Failure, config["failures"]), key=lambda f: f == Failure.schema):
            source = SCENARIOS[failure][1]
            prior = grouped.get(source, (clean, []))
            grouped[source] = (inject_payload(prior[0], failure, config["severity"]), [*prior[1], failure.value])
        for source, (after, failures) in grouped.items():
            change_id = hashlib.sha256(f'{source}/{clean["order_id"]}'.encode()).hexdigest()[:32]
            mutations.append(dict(simulation_id=sid, change_id=change_id, source=source,
                                  order_id=clean["order_id"], before=clean, after=after))
            truth.extend(dict(simulation_id=sid, change_id=change_id, failure=f) for f in failures)
        if len(mutations) >= 1000:
            bulk(connection, sandbox, mutations)
            bulk(connection, labels, truth)
            if connection.dialect.name == "sqlite":
                append_local_changes(connection, mutations, "INSERT")
            mutations, truth = [], []
    bulk(connection, sandbox, mutations)
    bulk(connection, labels, truth)
    connection.execute(update(simulations).where(simulations.c.id == sid)
                       .values(state="awaiting_change", updated_at=now()))
    record(connection, "failure_injected", sid, affected_orders=limit, seed=config["seed"],
           failures=config["failures"], window_minutes=config["duration_minutes"])
    if connection.dialect.name == "sqlite":
        append_local_changes(connection, mutations, "INSERT")
        if limit:
            record(connection, "development_changes_recorded", sid, source="transactional outbox")
            enqueue(connection, "propagate0", sid, idempotent=True)
    if not limit:
        raise ValueError("No eligible baseline orders for this time window")


def append_local_changes(connection, rows, operation):
    values = (dict(id=hashlib.sha256(f'{row["simulation_id"]}/{row["change_id"]}/{operation}'.encode()).hexdigest()[:40],
                   simulation_id=row["simulation_id"], operation=operation, position=None,
                   payload={"transport": "development_outbox", "change_id": row["change_id"],
                            "before": dict(row) | {"created_at": str(row.get("created_at"))} if operation == "DELETE" else None,
                            "after": dict(row) | {"created_at": str(row.get("created_at"))} if operation == "INSERT" else None})
              for row in rows)
    bulk(connection, changes, values)
