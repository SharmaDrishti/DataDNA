# Architecture

## Design decisions

| Decision | Reason |
| --- | --- |
| PostgreSQL as storage, queue, and change feed | Queue work, projections, and audit rows share a transactional boundary. A native slot can survive a consumer outage without a broker. |
| Synthetic warehouse baseline plus sparse overlays | Constrained facts remain suitable for validation and learning. Malformed rows stay expressible in JSONB. Storage scales with affected records and projection fanout. |
| One job per propagation depth | Each completed depth becomes visible to the console. Pausing and retrying can occur between job commits. |
| Append-only audit and injection labels | Recovery removes corruption while preserving the historical evidence and ML labels. |
| Read-only query catalog | The application can show real query plans with bounded execution and parameters. |
| Explainable local inference | Rules tie to business contracts. Statistical and learned scores use observable measured features. Recovery is deterministic. |
| Development outbox profile | The product workflow can be developed without Docker. The UI identifies the local transport and exposes only the SQL features available in that profile. |

## Workflow

1. A queued generation job creates a dataset, related entities, orders and facts. The worker validates its relational and financial constraints before changing the status to ready.
2. The simulator picks order IDs deterministically from the window ending at the latest baseline order. It writes a before/after payload per order and affected source, plus separate immutable injected conditions. Duplicate settlements contain repeated transaction records and references in the sandbox payload.
3. PostgreSQL publishes overlay writes. The CDC service persists committed row images and enqueues the first propagation job before acknowledging the WAL position.
4. A recursive CTE discovers bounded paths, matching upstream and downstream through adjacency rows. Projection workers compute per-node transformations from the affected source payloads. When several routes converge, the worker merges field changes by source and materializes the destination once per affected order. The graph reads persisted projections.
5. Detection runs at the source and compares rules and available clean-trained models. Drift uses paired snapshot samples as two empirical distributions. Impact uses per-source changes for local exposure and the materialized finance output for reporting discrepancies.
6. An incident report includes injected source evidence, candidate systems inferred from findings and ancestor paths, source change records, historical signatures, and downstream impact. Inference requires a captured change and a unique upstream-most candidate.
7. A recovery preview records an ordered digest of the sandbox changes. A transaction verifies its digest, compares affected records with the baseline, removes affected projections and overlays, reruns baseline integrity checks, and commits a new audit event.

See the [database guide](DATABASE.md) for the tables and indexes behind this workflow.

## Simultaneous failures and propagation

Failures on the same source compose in scenario order, with breaking schema edits applied last. Distinct sources merge per destination in deterministic source order. Conflicting edits to a shared derived field use the last source in that order. The provenance path shown for a combined projection is one representative path at its scheduled depth. The traversal also returns a shortest path per reachable node with a depth cap of eight and cycle detection.

The scheduler uses full order snapshots as transformation inputs. Each node consumes its schema-relevant subset and emits a stored projection when its output changes. Healthy consumers can still be reachable in the graph when the corrupted field has no effect on their projection.

The simulation duration describes the range of eligible business event time. Jobs finish when the associated transformations commit. Pause lets an operator hold pending injection or propagation jobs. Reset creates a pristine draft and retains the original incident and evidence. Replay creates a new audited run from the same seed.

## Monitoring

Workers record queue depth, last-minute capture throughput, and WAL lag. TimescaleDB aggregates and retains those samples. Prometheus scrapes the API metrics endpoint and Grafana graphs counts, latency and throughput. API latency is a process-local arithmetic mean over measured REST requests. An API restart resets the API counters.

## Scaling

Generation writes in batches. The benchmark exercised the 1.5M baseline with 3% affected records in its last 30 days. A single uncapped failure configuration still creates one database transaction for all its overlays. Decoder memory scales with the largest replication transaction. The queue uses SKIP LOCKED and transactional claims across workers. The local SQLite profile serializes writers.

A future high-write profile can split injection into checkpointed chunks, add independently owned replication consumers, and archive older evidence. Benchmarks should include those workloads before claiming production throughput.
