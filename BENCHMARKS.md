# Benchmarks

Measured locally on a MacBook Air with Apple M4, 10 CPU cores, 16 GB RAM, macOS 15.7.4, and Python 3.14.2. The run used the SQLite development profile and the FastAPI in-process client. It exercised the actual durable queue, transformations, models, and recovery workers.

To repeat just the small tier, run `python -m scripts.benchmark --sizes small` from the repository root.

## Baseline ingestion

| Size | Records | Orders | Ingestion | Rows/s |
| --- | ---: | ---: | ---: | ---: |
| Small | 9,297 | 1,250 | 122.23 ms | 76,058 |
| Medium | 102,108 | 13,800 | 1,099.14 ms | 92,898 |
| Large | 1,515,101 | 207,000 | 19,994.35 ms | 75,776 |

## Queries and repair

| Size | Payment join | Rolling SQL | Customer index | Customer scan | Catalog cosine | Injection to finding | End-to-end recovery |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Small | 0.255 ms | 0.942 ms | 0.021 ms | 0.065 ms | 0.475 ms | 16.450 ms | 12.120 ms |
| Medium | 0.254 ms | 7.723 ms | 0.017 ms | 0.814 ms | 0.500 ms | 11.440 ms | 179.100 ms |
| Large | 0.265 ms | 253.030 ms | 0.018 ms | 13.498 ms | 0.562 ms | 80.620 ms | 4,623.890 ms |

Peak process RSS was **525.16 MiB**. The final database used **496.05 MiB** for all three tiers and their workflow evidence. Query columns use medians of 11 warmed calls. Benchmark recovery time includes worker dispatch and the full baseline integrity pass. The scan was forced in SQLite, and the indexed query used its covering customer index. Each failure touched 3% of eligible records in the last 30 days, yielding 6, 61, 919 affected orders.

## ML evaluation

The small-tier run trained on **750** clean orders and evaluated **500** held-out clean and injected cases. Training took **639.85 ms**, with **0.01127 ms** batch inference per evaluation record.

| Detector | Precision | Recall | F1 | Average precision | False-positive rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| Z score | 1.000 | 0.468 | 0.638 | 0.842 | 0.000 |
| Robust z | 1.000 | 0.428 | 0.599 | 0.837 | 0.000 |
| Isolation forest | 0.909 | 0.040 | 0.077 | 0.705 | 0.004 |
| Autoencoder | 0.988 | 0.676 | 0.803 | 0.896 | 0.008 |
| Rules | 1.000 | 0.932 | 0.965 | 0.966 | 0.000 |

These are synthetic holdout results. The deterministic rules closely match most injection contracts. Isolation Forest recall was low at the clean-calibrated threshold. The autoencoder detected more held-out failures with a small increase in false positives.

## Reproduce

```sh
python -m scripts.benchmark --sizes small medium large --output /tmp/datadna-benchmark.json
```

With a migrated dedicated PostgreSQL instance and its CDC consumer running, set `DATABASE_URL` and add `--postgres`. That profile adds PostgreSQL planner details, pgvector retrieval latency, and WAL capture latency. Its figures are unmeasured in this workspace. The local cosine measurements use the small incident catalog and cannot establish pgvector or HNSW performance.

The raw measurements include plans, engine, hardware, seed, and phase timings. [Benchmark results](docs/local-benchmark.json)
