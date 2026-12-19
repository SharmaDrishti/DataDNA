"""Curated SQL with role switching, read-only transactions and bounded results."""
from time import perf_counter

from sqlalchemy import text

QUERIES = {
    "reconciliation": ("Payment reconciliation", "Commerce facts joined to the order ledger.",
        """SELECT o.order_id,o.region,o.amount_cents AS order_cents,f.amount_cents AS paid_cents,
        f.amount_cents-o.amount_cents AS difference_cents
        FROM orders o JOIN facts f USING(dataset_id,order_id)
        WHERE o.dataset_id=:ds AND f.kind='payments' ORDER BY o.order_id LIMIT 100"""),
    "rolling": ("Rolling order statistics", "Seven observed days of trailing volume and a rolling mean.",
        """WITH daily AS (
          SELECT substr(CAST(ordered_at AS text),1,10) AS day,count(*) AS orders,sum(amount_cents) AS revenue_cents
          FROM orders WHERE dataset_id=:ds GROUP BY 1
        ) SELECT day,orders,revenue_cents,avg(orders) OVER (
          ORDER BY day ROWS BETWEEN 7 PRECEDING AND 1 PRECEDING) AS prior_mean
          FROM daily ORDER BY day DESC LIMIT 100"""),
    "temporal": ("Temporal reconstruction", "Last operations log observed within the order event window.",
        """SELECT o.order_id,o.ordered_at,max(f.occurred_at) AS latest_log_at
        FROM orders o JOIN facts f ON f.dataset_id=o.dataset_id AND f.order_id=o.order_id
             AND f.kind='system_logs' AND f.occurred_at>=o.ordered_at
        WHERE o.dataset_id=:ds GROUP BY o.order_id,o.ordered_at ORDER BY o.order_id LIMIT 100"""),
    "metrics": ("Regional revenue", "Regional order count and revenue from the enterprise metrics view.",
        """SELECT region,orders,revenue_cents FROM enterprise_metrics WHERE dataset_id=:ds ORDER BY region LIMIT 100"""),
    "jsonb": ("Nested JSONB search", "Containment against nested settlement status, eligible for GIN.",
        """SELECT order_id,occurred_at,payload FROM facts WHERE dataset_id=:ds AND kind='payments'
        AND payload @> '{"nested":{"status":"settled"}}'::jsonb LIMIT 100"""),
    "spatial": ("Spatial warehouse lookup", "Radius search centered on New York using a geography index.",
        """SELECT warehouse_id,round(ST_Distance(point,ST_MakePoint(-74.006,40.713)::geography)::numeric) AS meters
        FROM warehouse_locations WHERE dataset_id=:ds AND
        ST_DWithin(point,ST_MakePoint(-74.006,40.713)::geography,1200000) ORDER BY meters LIMIT 100"""),
    "fuzzy": ("Customer entity match", "Trigram search ranks customers against a similar input spelling.",
        """SELECT entity_id,label,similarity(label,:q) AS score
        FROM entities WHERE dataset_id=:ds AND kind='customers' AND label % :q ORDER BY score DESC LIMIT 100"""),
    "logs": ("System log search", "Full-text search over system messages extracted from indexed JSONB.",
        """SELECT order_id,occurred_at,payload->>'message' AS message
        FROM facts WHERE dataset_id=:ds AND kind='system_logs'
        AND to_tsvector('english',coalesce(payload->>'message','')) @@ websearch_to_tsquery('english',:q)
        ORDER BY occurred_at DESC LIMIT 100"""),
    "timeseries": ("Hourly system samples", "TimescaleDB continuous aggregate of worker and WAL health.",
        """SELECT bucket,queue_depth,wal_lag_bytes FROM system_hourly ORDER BY bucket DESC LIMIT 100"""),
}
LOCAL_QUERIES = {"reconciliation", "rolling", "temporal", "metrics"}


def list_queries(engine):
    return [{"id": key, "label": label, "description": description, "sql": statement,
             "available": engine.dialect.name == "postgresql" or key in LOCAL_QUERIES}
            for key, (label, description, statement) in QUERIES.items()]


def run(engine, query_id, dataset_id, search="Morgan"):
    _, _, sql = QUERIES[query_id]
    params = {"ds": dataset_id or "", "q": search}
    postgres = engine.dialect.name == "postgresql"
    with engine.connect() as connection:
        with connection.begin():
            if postgres:
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                connection.exec_driver_sql("SET LOCAL ROLE datadna_reader")
                connection.exec_driver_sql("SET LOCAL statement_timeout='2500ms'")
                connection.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
                plan = connection.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql), params).scalar()[0]
            else:
                if query_id == "metrics":
                    sql = ("SELECT region,count(*) AS orders,sum(amount_cents) AS revenue_cents FROM orders "
                           "WHERE dataset_id=:ds GROUP BY region ORDER BY region LIMIT 100")
                plan = [dict(row) for row in connection.execute(text("EXPLAIN QUERY PLAN " + sql), params).mappings()]
            start = perf_counter()
            rows = [dict(row) for row in connection.execute(text(sql), params).mappings()]
            elapsed = (perf_counter() - start) * 1000
    return {"sql": sql, "rows": rows, "plan": plan, "elapsed_ms": round(elapsed, 3),
            "engine": engine.dialect.name}


def rolling_activity(connection, dataset_id, simulation_id):
    from math import sqrt

    day = "substr(CAST(ordered_at AS text),1,10)"
    extra = "(s.after->>'transaction_count')::integer" if connection.dialect.name == "postgresql" else (
        "json_extract(s.after, '$.transaction_count')")
    statement = text(f"""
        WITH base AS (
          SELECT {day} AS day,count(*) AS baseline
          FROM orders WHERE dataset_id=:ds GROUP BY 1
        ), changed AS (
          SELECT {day} AS day,sum({extra}-1) AS excess
          FROM sandbox_changes s JOIN orders o ON o.dataset_id=:ds AND o.order_id=s.order_id
          WHERE s.simulation_id=:sid AND s.source='payments' GROUP BY 1
        ), sampled AS (
          SELECT base.day,baseline,baseline+coalesce(excess,0) AS transactions,
                 avg(1.0*baseline) OVER trail AS mean,
                 avg(1.0*baseline*baseline) OVER trail AS mean_square
          FROM base LEFT JOIN changed ON changed.day=base.day
          WINDOW trail AS (ORDER BY base.day ROWS BETWEEN 14 PRECEDING AND 1 PRECEDING)
        ) SELECT * FROM sampled ORDER BY day DESC LIMIT 60
    """)
    results = []
    for row in reversed(connection.execute(statement, {"ds": dataset_id, "sid": simulation_id}).mappings().all()):
        mean = float(row["mean"]) if row["mean"] is not None else None
        z = None
        if mean is not None:
            deviation = sqrt(max(0, float(row["mean_square"]) - mean ** 2))
            z = (row["transactions"] - mean) / max(deviation, 1.0)
        results.append({"day": row["day"], "baseline": row["baseline"], "transactions": row["transactions"],
                        "rolling_mean": round(mean, 3) if mean is not None else None,
                        "z_score": round(z, 3) if z is not None else None, "flagged": z is not None and abs(z) >= 3})
    return results
