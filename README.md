# DataDNA

**Intelligent Data Resilience & Failure Intelligence Platform**

DataDNA is a crash-test laboratory for data infrastructure. A repeat payment, late pipeline event, or broken contract can change the numbers in a warehouse long before anyone knows where the problem started. DataDNA lets you reproduce that failure in a synthetic retail enterprise, follow its effects to downstream systems, and verify a repair against the clean baseline.

## Start the laboratory

Requires Docker with Compose and Python 3 for local credential generation. The full Compose stack was verified on an Apple M4 Mac. The database image publishes native Linux ARM64 and AMD64 variants. [Image tags and platforms](https://hub.docker.com/r/timescale/timescaledb-ha/tags)

```sh
make up
```

Open **http://localhost:8080** and select **Guided demo**. The console prepares the small synthetic baseline on first open. Use `docker compose ps` to check initial image pulls and migration progress. `make down` stops services and preserves this project's volumes. To run without the observability services, use `python3 scripts/configure.py` followed by `docker compose up --build -d`.

| Interface | Local address |
| --- | --- |
| DataDNA | http://localhost:8080 |
| FastAPI OpenAPI | http://localhost:8000/openapi.json |
| Swagger UI | http://localhost:8000/docs |
| API health | http://localhost:8000/api/health |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 |

These are the default ports. If you change a port in `.env`, use that port in the corresponding URL. Run `docker compose ps` to see the ports published by the running services. Grafana uses the password generated in `.env`.

### Lightweight development

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
npm ci --prefix frontend
make dev-api
```

In a second shell run `DATADNA_API_PORT=8000 make dev-web` and open the URL printed by Vite. The explicit port points the frontend at `make dev-api` even if the root `.env` configures a different Compose port. FastAPI creates a local SQLite database and starts its worker. The console labels this profile **Development outbox**. PostgreSQL is required for WAL capture, extension queries, read-only role isolation, and TimescaleDB telemetry. Python 3.14.2 on Apple M4 was exercised locally and the Compose configuration targets Python 3.12.

## Follow a failure

1. Open **Guided demo** and review the baseline counts and revenue.
2. Inject a duplicate settlement for 3% of orders in the selected time window.
3. Trace source changes to ETL, the warehouse, finance, BI, and the feature store.
4. Review contract violations, the inferred root, historical matches, and simulated exposure.
5. Generate a dry-run preview, review the affected values, and explicitly approve the recovery.
6. Open the final report and confirm verified snapshots and zero remaining sandbox exposure.

The app also includes 15 configurable failures, deterministic replay, pause/resume between jobs, upstream and downstream graph exploration, an SQL engineering catalog, reproducible detector evaluation, and system monitoring. [Walkthrough and screenshots](DEMO_GUIDE.md)

## Screenshots

![DataDNA overview with live PostgreSQL WAL activity](docs/screenshots/overview.png)

[Guided recovery and incident report](docs/screenshots/recovery.png)

## Architecture

```mermaid
flowchart LR
    Console["React and TypeScript console"] <-->|"REST + WebSocket"| API["FastAPI"]
    API --> PG[("PostgreSQL")]
    PG --> Baseline["Synthetic baseline"]
    PG --> Queue["SKIP LOCKED job queue"]
    Queue --> Worker["Python workers"]
    Worker --> Overlay["Sandbox changes"]
    Overlay -->|"pgoutput WAL publication"| CDC["Logical replication consumer"]
    CDC -->|"Journal + enqueue, then acknowledge"| PG
    Worker --> Projection["Lineage projections and findings"]
    Worker --> Recovery["Preview-bound transactional recovery"]
    PG -->|"LISTEN/NOTIFY"| API
    API --> Prom["Prometheus / Grafana"]
```

- **Python and FastAPI** provide validated REST requests and cursor-based WebSocket replay. SQLAlchemy Core, Psycopg 2, and Alembic handle the database and migrations.
- **PostgreSQL** owns the job queue, audit journal, clean baseline, scenario overlays, and downstream projections. Recursive CTEs trace lineage, window functions calculate rolling volume, and relational joins reconcile orders and payments.
- **TimescaleDB, PostGIS, pgvector, and pg_trgm** support time-series metrics, shipment verification, incident retrieval, and fuzzy entity search. JSONB contains raw payloads and searchable evidence.
- **Faker, NumPy, Pandas, SciPy, scikit-learn, and PyTorch** generate reproducible data, identify drift, train detectors, and measure held-out performance. Optional Sentence Transformers use a pre-provisioned local encoder.
- **React, TypeScript, Vite, Tailwind, and Recharts** power the console. The lineage explorer uses a canvas for edges and keyboard-accessible HTML controls for nodes.

The clean baseline uses relational keys and integer cents. The sandbox uses one overlay per affected order and source. Validation compares source snapshots, order payments, and row counts before committing a recovery. The read-only SQL Explorer accepts catalog IDs and typed parameters. [Architecture](ARCHITECTURE.md) · [Database engineering](DATABASE.md) · [ML methodology](ML_PIPELINE.md)

## Measured results and verification

See [Benchmarks](BENCHMARKS.md) for local ingestion, indexed and unindexed SQL, retrieval, detection, recovery, and memory measurements. The measured large baseline contains **1,515,101 records**. ML results come from separately held-out injected cases.

```sh
python -m pytest -q
python -m ruff check .
npm --prefix frontend run build
python -m scripts.benchmark --sizes small medium large --output /tmp/datadna-benchmark.json
```

The 24 local tests and production frontend build passed. The Apple Silicon Compose run passed PostgreSQL WAL capture across a CDC interruption, recovery and SQL integration, Prometheus and Grafana health checks, and the browser walkthrough through SQL Explorer, ML Evaluation, and System Monitoring. To repeat the complete verification, run `bash scripts/verify-local.sh`. [Build and verification status](BUILD_STATUS.md)

## Trade-offs and next steps

DataDNA is a single-operator, local laboratory. The queue and change log deliberately use PostgreSQL so job state, capture, and audit records can be kept in sync. The bounded DAG, deterministic fault models, and limited retail geography make demonstration and replay tractable. Production readiness would require separate API/worker roles, authenticated approval, an incident archive and retention policy, larger graph and WAL load tests, and evaluation against independently generated failures. The default catalog has a small synthetic vocabulary. Switching encoders requires a new lab database so the index uses a single embedding space.

## Architectural attribution

The PostgreSQL-first approach was inspired by **thanderoy/ais-tracker**, particularly its separation of replayable WAL capture from transient live alerts and its use of SQL for queueing, search, graphs, and geospatial processing. The public root listing showed no license, and standard license endpoints could not be retrieved during review. DataDNA uses original Python, SQL, models, and interface code. [Reference repository](https://github.com/thanderoy/ais-tracker) · [PostgreSQL capability notes](https://raw.githubusercontent.com/thanderoy/ais-tracker/main/docs/postgres-capabilities.md)

[API reference](API.md) · [Security model](SECURITY.md) · [Build status](BUILD_STATUS.md)
