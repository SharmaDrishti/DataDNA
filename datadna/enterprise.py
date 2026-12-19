"""Reproducible retail data and enterprise topology."""
from datetime import UTC, datetime, timedelta
from itertools import islice

import numpy as np
from faker import Faker
from sqlalchemy import Text, and_, cast, func, insert, or_, select, text, update

from datadna.db import datasets, edges, entities, facts, nodes, orders

SIZES = {"small": 1250, "medium": 13800, "large": 207000}
REGIONS = [
    ("Northeast", -74.006, 40.713), ("Central", -87.630, 41.878),
    ("South", -84.388, 33.749), ("West", -118.244, 34.052),
]
FACTS = ("transactions", "payments", "shipping", "inventory", "pipeline", "system_logs")
NODES = {
    "customers": ("Customer database", "Source", False),
    "products": ("Product catalog", "Source", False),
    "orders": ("Order management", "Source", True),
    "payments": ("Payment processing", "Source", True),
    "shipping": ("Shipping network", "Source", False),
    "inventory": ("Inventory management", "Source", False),
    "pipeline": ("Commerce ETL", "Pipeline", True),
    "warehouse": ("Data warehouse", "Storage", True),
    "finance": ("Financial reporting", "Consumer", True),
    "bi": ("BI dashboards", "Consumer", False),
    "features": ("ML feature store", "Consumer", False),
}
EDGES = (
    ("customers", "orders"), ("products", "orders"), ("orders", "payments"),
    ("orders", "inventory"), ("orders", "shipping"), ("payments", "pipeline"),
    ("inventory", "pipeline"), ("shipping", "pipeline"), ("pipeline", "warehouse"),
    ("warehouse", "finance"), ("warehouse", "bi"), ("warehouse", "features"), ("finance", "bi"),
)


def seed_topology(connection):
    if connection.scalar(select(func.count()).select_from(nodes)):
        return
    connection.execute(insert(nodes), [
        dict(id=k, label=v[0], category=v[1], critical=v[2]) for k, v in NODES.items()
    ])
    connection.execute(insert(edges), [dict(source=a, target=b) for a, b in EDGES])


def bulk(connection, table, rows, batch_size=1500):
    iterator = iter(rows)
    while batch := list(islice(iterator, batch_size)):
        connection.execute(insert(table), batch)


def build_entities(count, fake, rng):
    customers = max(64, count // 4)
    products = max(48, min(5000, count // 10))
    price = [int(max(400, x)) for x in rng.lognormal(8.0, .65, products)]
    for i in range(customers):
        region = REGIONS[int(rng.choice(4, p=[.28, .22, .23, .27]))][0]
        yield ("customers", f"C{i:07}", fake.name(), {"region": region, "segment": ("regular", "loyal", "guest")[i % 3]})
    for i, value in enumerate(price):
        yield ("products", f"P{i:06}", f"{['Home', 'Outdoor', 'Office', 'Tech'][i % 4]} item {i+1}",
               {"price_cents": value, "supplier_id": f"S{i % 24:03}"})
    for i in range(24):
        yield ("suppliers", f"S{i:03}", fake.company(), {"lead_days": 2 + i % 8})
    for i, (region, lon, lat) in enumerate(REGIONS):
        yield ("warehouses", f"W{i:02}", f"{region} fulfillment", {"region": region, "lon": lon, "lat": lat})
    for node, (label, category, critical) in NODES.items():
        yield ("pipeline_metadata", node, label, {
            "category": category, "critical": critical,
            "contract": {"version": 1, "currency": "USD", "financial_unit": "integer_cents"},
        })
    for month in range(1, 13):
        yield ("bi_reports", f"R{month:02}", f"FY25 month {month:02} sales", {"month": month, "currency": "USD"})


def baseline_batches(dataset_id, count, entities_rows, rng):
    customers = [row for row in entities_rows if row["kind"] == "customers"]
    products = [row for row in entities_rows if row["kind"] == "products"]
    depot = {region: (i, lon, lat) for i, (region, lon, lat) in enumerate(REGIONS)}
    days = np.arange(365)
    weights = 1 + 1.2 * (days > 310) + .28 * (days % 7 >= 4)
    order_days = np.sort(rng.choice(days, count, p=weights / weights.sum()))
    anchor = datetime(2025, 1, 1, tzinfo=UTC)
    for index, day in enumerate(order_days):
        customer = customers[min(len(customers) - 1, int(rng.beta(.8, 1.4) * len(customers)))]
        product = products[int(rng.integers(len(products)))]
        region = customer["payload"]["region"]
        warehouse, lon, lat = depot[region]
        quantity = min(7, int(rng.geometric(.69)))
        price = product["payload"]["price_cents"]
        amount = price * quantity
        at = anchor + timedelta(days=int(day), minutes=int(rng.integers(480, 1380)))
        order_id = f"O{index:08}"
        common = {"dataset_id": dataset_id, "order_id": order_id}
        order = dict(common, customer_id=customer["entity_id"], product_id=product["entity_id"],
                     warehouse_id=f"W{warehouse:02}", region=region, amount_cents=amount, quantity=quantity,
                     ordered_at=at, payload={"price_cents": price, "currency": "USD", "channel": ("mobile", "web", "store")[index % 3]})
        ship_hours = 16 + int(rng.integers(48))
        specs = [
            ("transactions", 0, amount, {"transaction_ref": f"T{index:08}", "currency": "USD"}),
            ("payments", 1, amount, {"payment_ref": f"PAY{index:08}", "processor": "Northstar", "nested": {"status": "settled"}}),
            ("shipping", ship_hours * 60, 0, {"region": region, "lon": lon + float(rng.normal(0, .45)),
                                               "lat": lat + float(rng.normal(0, .45)), "hours": ship_hours}),
            ("inventory", 5, 0, {"quantity_delta": -quantity, "warehouse_id": f"W{warehouse:02}"}),
            ("pipeline", 8, 0, {"delay_minutes": 8, "version": 1}),
            ("system_logs", 9, 0, {"level": "info", "message": "Settlement export completed", "context": {"service": "commerce-etl"}}),
        ]
        if rng.random() < .045:
            specs.append(("refunds", 10080, -price, {"reason": "returned item", "quantity": 1}))
        yield order, [dict(common, kind=kind, amount_cents=value, occurred_at=at + timedelta(minutes=offset), payload=payload)
                      for kind, offset, value, payload in specs]


def validate(connection, dataset_id):
    order_count = connection.scalar(select(func.count()).select_from(orders).where(orders.c.dataset_id == dataset_id))
    fact_counts = dict(connection.execute(
        select(facts.c.kind, func.count()).where(facts.c.dataset_id == dataset_id).group_by(facts.c.kind)
    ).all())
    entity_counts = dict(connection.execute(
        select(entities.c.kind, func.count()).where(entities.c.dataset_id == dataset_id).group_by(entities.c.kind)
    ).all())
    mismatch = connection.scalar(select(func.count()).select_from(
        facts.join(orders, and_(facts.c.dataset_id == orders.c.dataset_id, facts.c.order_id == orders.c.order_id))
    ).where(facts.c.dataset_id == dataset_id, facts.c.kind.in_(("transactions", "payments")),
            facts.c.amount_cents != orders.c.amount_cents))
    business_faults = connection.scalar(select(func.count()).select_from(
        facts.join(orders, and_(facts.c.dataset_id == orders.c.dataset_id, facts.c.order_id == orders.c.order_id))
    ).where(facts.c.dataset_id == dataset_id, or_(
        facts.c.occurred_at < orders.c.ordered_at,
        and_(facts.c.kind == "inventory", or_(
            facts.c.payload["quantity_delta"].as_integer().is_distinct_from(-orders.c.quantity),
            facts.c.payload["warehouse_id"].as_string().is_distinct_from(orders.c.warehouse_id))),
        and_(facts.c.kind == "shipping", facts.c.payload["region"].as_string().is_distinct_from(orders.c.region)),
        and_(facts.c.kind == "refunds", or_(facts.c.amount_cents >= 0, facts.c.amount_cents < -orders.c.amount_cents)),
    )))
    invalid = connection.scalar(select(func.count()).select_from(
        entities.alias("products").join(
            entities.alias("suppliers"),
            text("products.dataset_id = suppliers.dataset_id AND suppliers.kind = 'suppliers' "
                 "AND suppliers.entity_id = " + (
                     "products.payload->>'supplier_id'" if connection.dialect.name == "postgresql"
                     else "json_extract(products.payload, '$.supplier_id')"
                 )),
            isouter=True,
        )
    ).where(text("products.kind = 'products' AND products.dataset_id = :ds AND suppliers.entity_id IS NULL")).params(ds=dataset_id))
    if not order_count or mismatch or business_faults or invalid or any(fact_counts.get(kind) != order_count for kind in FACTS):
        raise ValueError("Baseline failed relationship, event, inventory, refund, or payment checks")
    revenue = connection.scalar(select(func.sum(orders.c.amount_cents)).where(orders.c.dataset_id == dataset_id))
    return dict(records=order_count + sum(fact_counts.values()) + sum(entity_counts.values()),
                orders=order_count, baseline_revenue_cents=revenue, counts={"orders": order_count, **entity_counts, **fact_counts},
                reconciled=True)


def generate(connection, dataset_id, size, seed):
    count = SIZES[size]
    rng = np.random.default_rng(seed)
    fake = Faker("en_US")
    fake.seed_instance(seed)
    entity_rows = [dict(dataset_id=dataset_id, kind=kind, entity_id=identifier, label=label, payload=payload)
                   for kind, identifier, label, payload in build_entities(count, fake, rng)]
    bulk(connection, entities, entity_rows)
    iterator = baseline_batches(dataset_id, count, entity_rows, rng)
    while batch := list(islice(iterator, 1200)):
        bulk(connection, orders, (order for order, _ in batch))
        bulk(connection, facts, (fact for _, related in batch for fact in related))
    month = func.substr(cast(orders.c.ordered_at, Text), 6, 2).label("month")
    reports = connection.execute(select(month, func.count().label("orders"),
        func.sum(orders.c.amount_cents).label("revenue_cents"))
        .where(orders.c.dataset_id == dataset_id).group_by(month)).mappings()
    for report in reports:
        connection.execute(update(entities).where(
            entities.c.dataset_id == dataset_id, entities.c.kind == "bi_reports",
            entities.c.entity_id == "R" + report["month"]
        ).values(payload={"month": int(report["month"]), "currency": "USD",
                          "orders": report["orders"], "revenue_cents": report["revenue_cents"]}))
    if connection.dialect.name == "postgresql":
        connection.execute(text("""
            INSERT INTO warehouse_locations
            SELECT dataset_id,entity_id,ST_SetSRID(ST_MakePoint(
                (payload->>'lon')::float8,(payload->>'lat')::float8),4326)::geography
            FROM entities WHERE dataset_id=:ds AND kind='warehouses'
        """), {"ds": dataset_id})
    summary = validate(connection, dataset_id)
    connection.execute(update(datasets).where(datasets.c.id == dataset_id)
                       .values(state="ready", summary=summary))
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql("REFRESH MATERIALIZED VIEW enterprise_metrics")
    return summary
