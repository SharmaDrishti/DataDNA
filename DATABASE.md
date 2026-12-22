# Database engineering

## Schema

| Relations | Purpose |
| --- | --- |
| `datasets`, `entities`, `orders`, `facts` | Isolated clean baseline. Composite keys scope customers, products, warehouses, and child facts to their dataset. Order totals use integer cents. |
| `nodes`, `edges` | Adjacency list for 11 systems. Recursive traversal guards against cycles and excessive depth. |
| `simulations`, `sandbox_changes`, `injection_labels` | Configuration, mutable sandbox row images, and immutable injected-condition labels. |
| `projections`, `findings` | Per-node before/after output and source detection evidence. |
| `activity`, `change_events`, `recovery_previews` | Audit timeline, idempotent WAL row images, and preview digests. |
| `jobs`, `worker_heartbeats`, `evaluations` | Transactional job states, reporting leases, and measured model results. |
| `incident_history`, `warehouse_locations` | Searchable incidents and warehouse geography. |
| `enterprise_metrics`, `system_samples`, `system_hourly` | Regional order aggregates, time-series worker samples, and hourly continuous rollups. |

Alembic installs the shared schema and the PostgreSQL-specific DDL. Startup creates the replication slot before writes can reach the API. The lightweight profile initializes the shared schema and installs audit triggers when the API starts.

If `DATABASE_URL` is unset, the development server uses `datadna.sqlite` relative to its working directory.

## SQL and index examples

- **B-tree** matches lookup columns in the foreign keys and customer index. The worker queue uses a state/availability index. Audit and CDC endpoints index simulation identity.
- **GIN** speeds up JSONB containment, indexed full-text search over nested system log messages, and incident descriptions. Trigram indexes support fuzzy search over names and incident titles.
- **GiST** supports `ST_DWithin` on WGS84 warehouse points. The shipping detector uses PostGIS geography distance to verify anomalies in the PostgreSQL profile.
- **BRIN** stores page-level summaries for timestamp windows on naturally time-clustered facts. It is a low-storage option for broader time filters.
- **HNSW** indexes 384-dimensional incident vectors for cosine nearest-neighbor lookup. PostgreSQL can choose a sequential scan for the starter catalog.
- **Windows and temporal joins** compare transaction volume with previous observations and reconstruct order context from timestamped operational logs. The financial reconciliation joins each payment to its baseline order.
- **Materialization** keeps regional order totals in a materialized view. The worker refreshes it when a baseline is generated. TimescaleDB stores daily metric chunks, compresses eligible chunks after seven days, retains raw samples for 30 days, and refreshes hourly metrics on a one-hour schedule.

The SQL Engineering Explorer executes curated queries as `datadna_reader` in a read-only transaction. It uses a 2.5 second statement timeout, a 500 ms lock timeout, and a 100-row result cap. PostgreSQL returns JSON `EXPLAIN (ANALYZE, BUFFERS)` output. The development profile uses SQLite query plans for its catalog subset.

## WAL CDC and checkpoints

`datadna_changes` publishes INSERT, UPDATE, and DELETE on `sandbox_changes`. `REPLICA IDENTITY FULL` provides old rows for updates and deletes. The dedicated consumer opens the `datadna_slot` logical replication slot with native `pgoutput` and protocol version 1.

The consumer buffers row messages through their transaction commit and derives an event key from commit LSN and row ordinal. A database transaction atomically inserts unique row images, appends the capture event, and enqueues a single propagation job. Only then does it acknowledge the transaction end LSN. A crash between those two steps can cause replay, which is safe under the event key and idempotent queue constraint. The worker emits transactional logical heartbeat messages during quiet periods so the consumer can advance the slot after otherwise unpublished work.

A durable audit cursor backs reconnecting WebSockets. Transactional `NOTIFY` wakes subscribers, while a timer and indexed journal query cover missed notifications. The cursor is separate from the WAL checkpoint.

To inspect the slot from the dedicated service:

```sh
docker compose exec postgres psql -U datadna -d datadna -c \
  "SELECT slot_name, active, confirmed_flush_lsn, pg_wal_lsn_diff(pg_current_wal_lsn(),confirmed_flush_lsn) AS bytes FROM pg_replication_slots"
```

The Compose profile caps retained slot WAL at 4 GiB. If a slot becomes invalid after a sustained interruption, retained changes may be unavailable. The local lab requires a new clean run or administrative resynchronization before accepting an end-to-end CDC claim. The integration test stops the consumer briefly, injects a failure, restarts it, then checks durable INSERT, UPDATE, and DELETE capture.
