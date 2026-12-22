# Build status

## Verified on Apple Silicon

On December 1, 2026, the full Docker Compose verification passed on an Apple M4 Mac using Docker Engine 29.10.1 and Compose v5.8.1.

| Check | Result |
| --- | --- |
| Local Python suite | 24 passed, covering all 15 scenarios, reproducible data, SQL, anomaly detection, recovery and WebSocket replay |
| Frontend production build | TypeScript and Vite passed |
| Docker Compose | PostgreSQL, API, CDC consumer, worker and frontend reported healthy. The PostgreSQL migration and replication slot initialized successfully. |
| Live PostgreSQL integration | 1 passed in 7.19 seconds. The test stopped and restarted the consumer, checked replay and durable INSERT, UPDATE and DELETE capture, verified recovery, and executed the PostgreSQL query catalog. |
| Observability | Prometheus and Grafana responded to HTTP health checks |
| Browser walkthrough | Passed through simulated injection, explicit recovery approval, verified recovery, lineage, SQL execution plans, ML evaluation and system monitoring. |
| Screenshots | Captured from the running PostgreSQL stack and reviewed. [Overview](docs/screenshots/overview.png) · [Guided recovery](docs/screenshots/recovery.png) |

The guided run had **six affected orders** and **$188.80 in simulated exposure**. After recovery, the application verified all six orders against the baseline and showed **$0.00** remaining exposure.

The live PostgreSQL test requires a running Compose stack. It skips when `DATADNA_POSTGRES_API` is unset. The full verification script is `bash scripts/verify-local.sh`.

## Implementation phases

1. **Database foundation** — SQLAlchemy schema, Alembic migration, PostgreSQL extensions, audit constraints, logical publication, durable queue, time-series policies and read-only SQL role.
2. **Synthetic baseline** — deterministic generation and relational, inventory, refund and payment validation. The seed-42 small tier contains 9,297 records, including 1,250 orders. The measured large tier contains 1,515,101 records.
3. **Failure injection and capture** — 15 failure contracts, deterministic time-window sampling, per-simulation overlays, immutable audit labels, and pgoutput row images persisted before WAL acknowledgement. SQLite uses a labeled development outbox.
4. **Lineage and propagation** — bounded recursive traversal, cycle protection, persisted downstream projections, converging source merges and business impact calculations.
5. **Detection and retrieval** — contract checks, rolling statistics, drift tests, Isolation Forest, a PyTorch autoencoder, and a searchable incident catalog backed by pgvector in the PostgreSQL profile.
6. **Recovery** — preview digest, explicit approval, transactional restoration, audit history and validation against the clean baseline.
7. **Console and API** — FastAPI REST and WebSocket endpoints, React console, guided demonstration and SQL execution plans. The lineage graph uses canvas edges and keyboard-accessible HTML nodes.
8. **Monitoring and benchmarking** — Prometheus, Grafana, Docker Compose, CI, and measured SQLite benchmarks for all three tiers. The benchmark covers ingestion, indexed and forced-scan SQL, local similarity search, detection and recovery. [Measured results](BENCHMARKS.md)
9. **End-to-end validation** — actual PostgreSQL and browser verification, with the results recorded above.

## Verification fixes

- The managed coding session could see Docker Desktop but could not connect to its Unix socket. Verification ran from macOS Terminal with `bash scripts/verify-local.sh`.
- The original run reached PostgreSQL and completed its migration. API binding conflicted with an existing process on host port `8000`. The untracked local Compose configuration now uses `18000` for the API. The frontend remains on `8080`.
- When Compose recreated the API container, the original frontend proxy continued using the old address and returned HTTP 502. The frontend now refreshes the API address through Docker DNS. Both the frontend health check and the browser preflight exercise the proxied API.

## Scope and follow-up

PostgreSQL query, pgvector and WAL benchmark measurements can be collected with the documented `--postgres` benchmark mode. The recorded large-tier metrics use SQLite. Ruff is configured in CI and was unavailable in the managed shell. See the [README](README.md) for deployment and production-hardening trade-offs.

## Architectural reference

The reference project uses Go, a PostgreSQL queue, TimescaleDB, spatial lookups, searchable raw payloads, bounded traversal, vector similarity and a durable WAL feed separate from notifications. DataDNA applies these patterns to an independent Python and SQL design for synthetic retail data. No license was visible in the reference repository root and no reference source code was copied. [Reference repository](https://github.com/thanderoy/ais-tracker)
