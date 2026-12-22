# Detection and ML pipeline

## Training and holdout

Start training in **ML Evaluation** with a validated baseline. The worker uses a seeded permutation of up to 2,200 order IDs, with 60% training, 20% calibration, and 20% evaluation. Training and threshold selection use clean observations. The evaluation compares held-out clean rows with separate, failure-injected copies of those same held-out IDs. The injected labels are metric targets only. They are never included in feature vectors.

Each held-out order is assigned to one failure scenario for its injected copy. The clean copy of that order remains part of the evaluation set.

The eight numerical inputs are log payment, reconciliation ratio, transaction count, pipeline delay, inventory difference, shipment distance, log unit price, and quantity. IDs, incident type, source, seed, and the truth labels are excluded.

| Method | Signal |
| --- | --- |
| Data contracts | Duplicate transaction references, missing or invalid keys, type and schema mismatches, time constraints, book-to-payment reconciliation, geographic checks, and inventory invariants. |
| Z-score | Largest absolute standardized feature deviation from a clean training mean. |
| Robust Z-score | Largest median-centered deviation, scaled by robust MAD with a documented spread fallback. |
| Rolling Z-score | Order-aligned transaction volume against the previous 14 observed baseline days using SQL windows. Its chart reports points at or beyond three standard deviations. |
| Isolation Forest | 100 clean-trained trees rank unusual multivariate feature combinations. |
| Autoencoder | A 16/4/16 CPU neural network minimizes clean reconstruction error for 24 epochs using Adam. |
| Distribution drift | Two-sample Kolmogorov–Smirnov statistic with a Bonferroni threshold over eight features. |

Numeric detectors use the 98th percentile of clean calibration scores. The runtime ensemble signals when at least two calibrated methods agree. Explicit rules can independently create a finding. A finding shows rule evidence, scores, robust feature deviations, and reconstruction contributions. Those contributions describe deviations, rather than proving a causal effect. Without a model artifact, rules and rolling or distribution tests still run.

## Artifacts and metrics

Each run writes `autoencoder.pt`, `calibration.joblib`, and `metadata.json` to `ARTIFACT_DIR/<evaluation-id>/`. The database holds the same run identity and the measured operational report. The evaluator computes precision, recall, F1, average precision, false-positive rate, confusion counts, precision–recall curve coordinates, and recall per scenario. Runtime time-to-detection measures the interval from committed scenario injection logging to assessed findings. Batch inference milliseconds per record are reported separately.

Use only artifacts produced by the local worker. Deserializing arbitrary Joblib artifacts executes code.

## Incident similarity

The bundled offline encoder hashes normalized domain terms and bigrams into a 384-dimensional vector. A small domain synonym list aligns payment, settlement, and transaction terminology. PostgreSQL uses cosine nearest-neighbor search and HNSW. SQLite uses exact NumPy cosine scores. You can install the `semantic` extra and set `SENTENCE_MODEL_PATH` to a compatible, locally provisioned 384-dimensional Sentence Transformers model before starting a fresh database. Initialization and inference request local files only.

## Interpretation

The evaluation distribution has equal numbers of clean and injected cases. The simulation's contract-compatible drift can pass rule checks while changing the underlying payment distribution. Conversely, an unusual clean observation can be flagged by a statistical detector. The fixed synthetic failure family, small class sizes, and shared baseline generation process limit extrapolation. Detailed measured metrics appear in [Benchmarks](BENCHMARKS.md).
