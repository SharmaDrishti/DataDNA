"""Bounded SQL graph traversal and materialized sandbox transformations."""
import hashlib
from collections import defaultdict
from itertools import groupby, islice

import numpy as np

from sqlalchemy import func, select, text, update

from datadna.db import findings, nodes, now, projections, sandbox, simulations
from datadna.enterprise import bulk
from datadna.workflow import enqueue, record

MAX_DEPTH = 8


def traverse(connection, source, direction="downstream", depth=MAX_DEPTH):
    start, end = ("source", "target") if direction == "downstream" else ("target", "source")
    cast = "CAST(id AS text)"
    position = "instr" if connection.dialect.name == "sqlite" else "strpos"
    statement = text(f"""
        WITH RECURSIVE walk(node, depth, path) AS (
          SELECT {cast}, 0, '|' || id || '|' FROM nodes WHERE id=:source
          UNION ALL
          SELECT CAST(e.{end} AS text), w.depth+1, w.path || e.{end} || '|'
          FROM walk w JOIN edges e ON e.{start}=w.node
          WHERE w.depth < :depth AND {position}(w.path, '|' || e.{end} || '|') = 0
        ), ranked AS (
          SELECT *, row_number() OVER (PARTITION BY node ORDER BY depth, path) AS rank FROM walk
        )
        SELECT r.node, r.depth, r.path, n.critical FROM ranked r JOIN nodes n ON n.id=r.node
        WHERE r.rank=1 ORDER BY r.depth,r.node LIMIT 200
    """)
    return [dict(row, path=row["path"].strip("|").split("|"))
            for row in connection.execute(statement, {"source": source, "depth": depth}).mappings()]


def number(value):
    return value if isinstance(value, (int, float)) else 0


def transform(node, row):
    order = row.get("order_cents")
    payment = row.get("payment_cents")
    core = {"customer_id": row.get("customer_id"), "order_cents": order, "payment_cents": payment,
            "transaction_count": row["transaction_count"], "region": row["region"],
            "pipeline_ready": row["pipeline_delay_minutes"] <= 60 and row["schema_version"] == 1}
    if node == "pipeline":
        return {**core, "accepted": core["pipeline_ready"], "schema_version": row["schema_version"],
                "delay_minutes": row["pipeline_delay_minutes"], "shipped_region": row["ship_region"],
                "inventory_delta": row["inventory_delta"], "product_id": row["product_id"],
                "timestamp": row["timestamp"], "currency": row["currency"]}
    if node == "warehouse":
        return {**core, "booked_cents": number(payment) if core["pipeline_ready"] else 0,
                "stock_delta": row["inventory_delta"], "shipping_region": row["ship_region"],
                "product_id": row["product_id"], "timestamp": row["timestamp"], "currency": row["currency"]}
    if node in ("finance", "bi"):
        return {"booked_cents": number(payment) if core["pipeline_ready"] else 0,
                "reconciliation_cents": number(payment) - number(order), "region": row["region"],
                "transaction_count": core["transaction_count"]}
    if node == "features":
        return {"customer_id": core["customer_id"], "spend_cents": number(payment) if core["pipeline_ready"] else 0,
                "transaction_count": core["transaction_count"], "shipping_hours": row["ship_hours"],
                "stock_delta": row["inventory_delta"], "shipping_region": row["ship_region"]}
    return row


def merge_overlays(clean, overlays):
    result = clean.copy()
    for before, after in overlays:
        for field in before.keys() | after.keys():
            if field not in after:
                result.pop(field, None)
            elif before.get(field) != after[field]:
                result[field] = after[field]
    return result


def materialize(batch, paths, sid, depth):
    for order_id, rows in batch:
        source_rows = list(rows)
        if depth == 0:
            for row in source_rows:
                yield {key: row[key] for key in ("simulation_id", "change_id", "order_id", "before", "after")} | {
                    "node": row["source"], "depth": 0, "path": [row["source"]]}
            continue
        orders_by_node = defaultdict(list)
        for row in source_rows:
            for path in paths[row["source"]]:
                orders_by_node[path["node"]].append((path, row))
        for node, connected in orders_by_node.items():
            chosen = max((path for path, _ in connected), key=lambda path: (path["depth"], path["path"]))
            if chosen["depth"] != depth:
                continue
            clean = connected[0][1]["before"]
            corrupted = merge_overlays(clean, ((row["before"], row["after"]) for _, row in connected))
            before, after = (transform(node, version) for version in (clean, corrupted))
            if before == after:
                continue
            identity = hashlib.sha256(f"projection/{node}/{order_id}".encode()).hexdigest()[:32]
            yield dict(simulation_id=sid, change_id=identity, node=node, order_id=order_id, depth=depth,
                       before=before, after=after, path=chosen["path"])


def calculate_impact(connection, simulation):
    sid = simulation["id"]
    affected, by_order = set(), defaultdict(list)
    for row in connection.execute(select(sandbox).where(sandbox.c.simulation_id == sid)
                                  .order_by(sandbox.c.source)).mappings():
        affected.add(row["before"]["customer_id"])
        by_order[row["order_id"]].append((row["before"], row["after"]))
    duplicate = discrepancy = inventory = observed = 0
    regional = defaultdict(lambda: {"orders": 0, "simulated_exposure_cents": 0})
    for sources in by_order.values():
        clean = sources[0][0]
        merged = merge_overlays(clean, sources)
        clean_finance, bad_finance = (transform("finance", row) for row in (clean, merged))
        booked_delta = bad_finance["booked_cents"] - clean_finance["booked_cents"]
        reconciliation = bad_finance["reconciliation_cents"]
        duplicate_exposure = clean["payment_cents"] * max(0, merged["transaction_count"] - 1)
        duplicate += duplicate_exposure
        inventory += abs(merged["inventory_delta"] - clean["inventory_delta"])
        exposure = max(abs(booked_delta), abs(reconciliation), duplicate_exposure)
        observed += exposure
        region = regional[clean["region"]]
        region["orders"] += 1
        region["simulated_exposure_cents"] += exposure
    discrepancy = sum(
        row["after"]["booked_cents"] - row["before"]["booked_cents"]
        for row in connection.execute(select(projections.c.before, projections.c.after).where(
            projections.c.simulation_id == sid, projections.c.node == "finance", projections.c.depth > 0)).mappings()
    )
    rows = connection.execute(select(projections.c.node, func.max(projections.c.depth),
                                     func.count(func.distinct(projections.c.order_id)))
                              .where(projections.c.simulation_id == sid).group_by(projections.c.node)).all()
    roots = set(connection.scalars(select(sandbox.c.source).where(sandbox.c.simulation_id == sid).distinct()))
    critical_nodes = set(connection.scalars(select(nodes.c.id).where(nodes.c.critical.is_(True))))
    denominator = connection.scalar(text("SELECT count(*) FROM orders WHERE dataset_id=:ds"),
                                    {"ds": simulation["dataset_id"]})
    return dict(affected_customers=len(affected), corrupted_records=sum(map(len, by_order.values())),
                affected_orders=len(by_order), affected_systems=len(rows),
                downstream_systems=sorted(node for node, depth, _ in rows if depth and node not in roots),
                depth=max((depth for _, depth, _ in rows), default=0),
                critical_systems=sorted(node for node, _, _ in rows
                                        if node in critical_nodes),
                reporting_discrepancy_cents=discrepancy,
                duplicate_exposure_cents=duplicate, inventory_discrepancy_units=inventory,
                simulated_exposure_cents=observed, severity=simulation["config"]["severity"],
                reliability_score=round(100 * (1 - len(by_order) / denominator), 2), regional=dict(regional),
                recovery_complexity="high" if len(rows) >= 7 else "moderate" if len(rows) >= 4 else "low",
                system_records={node: count for node, _, count in rows},
                methodology={
                    "simulated_exposure_cents": "Sum per order of the largest absolute booking delta, reconciliation mismatch, or excess transaction value.",
                    "reporting_discrepancy_cents": "Net change in booked payment across orders when the reporting branch is reached.",
                    "duplicate_exposure_cents": "Original payment multiplied by excess transactions per order.",
                    "reliability_score": "Percentage of baseline orders outside the affected set.",
                    "inventory_discrepancy_units": "Sum of absolute stock movement differences.",
                })


def propagate(connection, simulation, depth):
    from datadna.detection import assess_many, feature_vector
    from datadna.learning import drift_test

    sid = simulation["id"]
    config = simulation["config"]
    roots = list(connection.scalars(select(sandbox.c.source).where(sandbox.c.simulation_id == sid).distinct()))
    paths = {source: traverse(connection, source, depth=MAX_DEPTH if config["propagate"] else 0) for source in roots}
    remaining = max((p["depth"] for path in paths.values() for p in path), default=0)
    overlay_rows = connection.execute(select(sandbox).where(sandbox.c.simulation_id == sid).order_by(sandbox.c.order_id, sandbox.c.source)).mappings()
    anomalies = []
    spatial = {}
    if depth == 0 and connection.dialect.name == "postgresql" and "shipping" in roots:
        spatial = dict(connection.execute(text("""
             SELECT s.change_id, ST_Distance(w.point, ST_SetSRID(ST_MakePoint(
               (s.after->>'ship_lon')::float8,(s.after->>'ship_lat')::float8),4326)::geography)/1000
             FROM sandbox_changes s JOIN simulations sim ON sim.id=s.simulation_id
             JOIN warehouse_locations w ON w.dataset_id=sim.dataset_id AND w.warehouse_id=s.after->>'warehouse_id'
             WHERE s.simulation_id=:id AND s.source='shipping'
        """), {"id": sid}).all())
    drift_before, drift_after = [], []
    orders_stream = ((order_id, list(rows)) for order_id, rows in groupby(overlay_rows, key=lambda row: row["order_id"]))
    while group := list(islice(orders_stream, 300)):
        projection_rows = list(materialize(group, paths, sid, depth))
        if depth == 0:
            batch = [row for _, rows in group for row in rows]
            observed = assess_many([row["after"] for row in batch], [spatial.get(row["change_id"]) for row in batch])
            for row, evidence in zip(batch, observed, strict=True):
                if evidence["detected"]:
                    anomalies.append(dict(simulation_id=sid, change_id=row["change_id"], node=row["source"],
                                          evidence={**evidence, "order_id": row["order_id"]}))
                if len(drift_before) < 2500:
                    drift_before.append(feature_vector(row["before"]))
                    drift_after.append(feature_vector(row["after"]))
        bulk(connection, projections, projection_rows)
        bulk(connection, findings, anomalies)
        anomalies = []
    written = connection.scalar(select(func.count()).select_from(projections).where(
        projections.c.simulation_id == sid, projections.c.depth == depth))
    record(connection, "lineage_transformed", sid, depth=depth, transformed_records=written)
    if depth == 0:
        detection_count = connection.scalar(select(func.count()).select_from(findings).where(findings.c.simulation_id == sid))
        shift = drift_test(np.asarray(drift_before), np.asarray(drift_after)) if len(drift_before) >= 8 else []
        record(connection, "anomalies_assessed", sid, detected_records=detection_count,
               significant_drift=[item for item in shift if item["significant"]])
    if depth < remaining:
        enqueue(connection, f"propagate{depth + 1}", sid, idempotent=True)
        connection.execute(update(simulations).where(simulations.c.id == sid)
                           .values(state="propagating", updated_at=now()))
    else:
        impact = calculate_impact(connection, simulation)
        connection.execute(update(simulations).where(simulations.c.id == sid)
                           .values(state="active", impact=impact, updated_at=now()))
        record(connection, "impact_calculated", sid, systems=impact["affected_systems"],
               simulated_exposure_cents=impact["simulated_exposure_cents"])

