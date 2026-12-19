"""Contract rules and reusable clean-trained detector features."""
from datetime import datetime
from math import asin, cos, log1p, radians, sin, sqrt

import numpy as np

from datadna.enterprise import REGIONS

FEATURES = ("log_payment", "reconciliation_ratio", "transaction_count", "delay_minutes",
            "stock_difference", "shipping_distance_km", "log_unit_price", "quantity")


def distance(row):
    _, lon, lat = next(x for x in REGIONS if x[0] == row["region"])
    dlat, dlon = radians(row["ship_lat"] - lat), radians(row["ship_lon"] - lon)
    a = sin(dlat / 2) ** 2 + cos(radians(lat)) * cos(radians(row["ship_lat"])) * sin(dlon / 2) ** 2
    return 12742 * asin(sqrt(min(1, a)))


def numeric(value):
    return value if isinstance(value, (int, float)) else 0


def feature_vector(row, ship_distance=None):
    amount, payment = numeric(row.get("order_cents")), numeric(row.get("payment_cents"))
    return [log1p(max(0, payment)), (payment - amount) / max(amount, 1), row["transaction_count"],
            row["pipeline_delay_minutes"], abs(row["inventory_delta"] + row["quantity"]),
            distance(row) if ship_distance is None else ship_distance,
            log1p(row["price_cents"]), row["quantity"]]


def rules(row, values):
    evidence = []
    if row["customer_id"] is None:
        evidence.append("Order contract requires a customer identifier")
    elif not row["customer_id"].startswith("C"):
        evidence.append("Customer identifier is outside the canonical customer namespace")
    if not row["product_id"].startswith("P"):
        evidence.append("Product reference is outside the catalog namespace")
    if row["schema_version"] != 1 or "payment_cents" not in row:
        evidence.append("Payload violates the v1 payment schema")
    if not isinstance(row["order_cents"], int):
        evidence.append("Order amount requires an integer number of cents")
    if row["currency"] != "USD":
        evidence.append("Local ledger requires normalized USD amounts")
    if row["transaction_count"] > 1:
        evidence.append("Order has more than one settlement transaction")
    payment_refs = [item["transaction_ref"] for item in row["settlements"]]
    if len(set(payment_refs)) != len(payment_refs):
        evidence.append("Duplicate transaction references in the settlement ledger")
    if isinstance(row["order_cents"], int) and row.get("payment_cents") != row["order_cents"]:
        evidence.append("Order and payment amounts fail reconciliation")
    if datetime.fromisoformat(row["timestamp"]).year != 2025:
        evidence.append("Event is outside the synthetic enterprise ledger year")
    if row["pipeline_delay_minutes"] > 60:
        evidence.append("Pipeline exceeds the 60 minute processing SLA")
    if row["region"] != row["ship_region"] or values[5] > 850:
        evidence.append("Shipment lies outside its fulfillment region")
    if row["inventory_delta"] != -row["quantity"]:
        evidence.append("Inventory adjustment does not match units purchased")
    return evidence


def assess_many(rows, distances):
    from datadna.learning import score_available

    values = [feature_vector(row, ship_distance) for row, ship_distance in zip(rows, distances, strict=True)]
    models = score_available(values) if values else []
    for row, vector, model in zip(rows, values, models, strict=True):
        evidence = rules(row, vector)
        features = dict(zip(FEATURES, np.round(vector, 4).tolist(), strict=True))
        outlier = bool(model and model["outlier"])
        yield {"detected": bool(evidence) or outlier, "rules": evidence,
               "features": features, "model": model, "confidence": "contract violation" if evidence
               else "calibrated outlier" if outlier else "within thresholds"}


def assess(row, ship_distance=None):
    return next(assess_many([row], [ship_distance]))
