CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

ALTER TABLE facts ADD CONSTRAINT facts_object CHECK (jsonb_typeof(payload) = 'object');
ALTER TABLE sandbox_changes ADD CONSTRAINT sandbox_objects
    CHECK (jsonb_typeof(before) = 'object' AND jsonb_typeof(after) = 'object');
CREATE INDEX ix_facts_payload ON facts USING gin (payload jsonb_path_ops);
CREATE INDEX ix_facts_log_fts ON facts USING gin
    (to_tsvector('english', coalesce(payload->>'message', ''))) WHERE kind='system_logs';
CREATE INDEX ix_facts_time_brin ON facts USING brin (occurred_at);
CREATE INDEX ix_entity_label_trgm ON entities USING gin (label gin_trgm_ops);
ALTER TABLE incident_history ADD COLUMN search_doc tsvector GENERATED ALWAYS AS
    (to_tsvector('english', title || ' ' || description)) STORED;
ALTER TABLE incident_history ADD COLUMN vector_data vector(384);
CREATE INDEX ix_history_fts ON incident_history USING gin (search_doc);
CREATE INDEX ix_history_trgm ON incident_history USING gin (title gin_trgm_ops);
CREATE INDEX ix_history_hnsw ON incident_history USING hnsw (vector_data vector_cosine_ops);

CREATE TABLE warehouse_locations (
    dataset_id varchar(40) NOT NULL REFERENCES datasets(id),
    warehouse_id varchar(40) NOT NULL,
    point geography(Point, 4326) NOT NULL,
    PRIMARY KEY (dataset_id, warehouse_id)
);
CREATE INDEX ix_warehouse_point ON warehouse_locations USING gist (point);

CREATE MATERIALIZED VIEW enterprise_metrics AS
SELECT dataset_id, region, count(*) AS orders, sum(amount_cents) AS revenue_cents
FROM orders GROUP BY dataset_id, region;
CREATE UNIQUE INDEX ix_enterprise_metrics ON enterprise_metrics (dataset_id, region);

CREATE TABLE system_samples (
    sampled_at timestamptz NOT NULL DEFAULT now(),
    queue_depth integer NOT NULL,
    events_per_minute integer NOT NULL,
    wal_lag_bytes bigint
);
SELECT create_hypertable('system_samples', 'sampled_at', chunk_time_interval => INTERVAL '1 day');
ALTER TABLE system_samples SET (timescaledb.compress);
SELECT add_compression_policy('system_samples', INTERVAL '7 days');
SELECT add_retention_policy('system_samples', INTERVAL '30 days');
CREATE MATERIALIZED VIEW system_hourly WITH (timescaledb.continuous) AS
SELECT time_bucket('1 hour', sampled_at) AS bucket,
       avg(queue_depth) AS queue_depth, max(wal_lag_bytes) AS wal_lag_bytes
FROM system_samples GROUP BY 1 WITH NO DATA;
SELECT add_continuous_aggregate_policy('system_hourly',
    start_offset => INTERVAL '7 days', end_offset => INTERVAL '1 hour',
    schedule_interval => INTERVAL '1 hour');

CREATE FUNCTION reject_audit_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'DataDNA audit entries are append-only';
END $$;
CREATE TRIGGER immutable_activity BEFORE UPDATE OR DELETE OR TRUNCATE ON activity
    FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation();
CREATE TRIGGER immutable_labels BEFORE UPDATE OR DELETE OR TRUNCATE ON injection_labels
    FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation();

ALTER TABLE sandbox_changes REPLICA IDENTITY FULL;
CREATE PUBLICATION datadna_changes FOR TABLE sandbox_changes WITH (publish = 'insert, update, delete');

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datadna_reader') THEN
        CREATE ROLE datadna_reader NOLOGIN;
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO datadna_reader;
GRANT SELECT ON orders, facts, entities, nodes, edges, projections, warehouse_locations,
    enterprise_metrics, incident_history, system_samples, system_hourly, activity,
    change_events TO datadna_reader;
