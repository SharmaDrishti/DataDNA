# API reference

The development server serves `/openapi.json`, `/docs`, and `/redoc`. Interactive documentation may load renderer assets from a public CDN. Core API routes run locally.

`GET /api/health` runs a database connectivity check. A successful response includes `status: "ok"` and a `database` value of `sqlite` or `postgresql`.

| Method and path | Purpose |
| --- | --- |
| `GET /api/health`, `/api/overview`, `/api/monitoring` | Service health, enterprise metrics, and runtime sampling. |
| `POST /api/datasets`, `GET /api/datasets/{id}` | Generate and inspect a validated baseline. |
| `POST /api/demo/baseline` | Select or queue the seed-42 demonstration baseline. |
| `GET /api/scenarios` | Enumerate failure contracts and target systems. |
| `POST /api/simulations`, `GET /api/simulations/{id}` | Queue a failure and inspect its progress. |
| `POST /api/simulations/{id}/{action}` | Pause, resume, replay, or reset to a clean draft. |
| `GET /api/incidents`, `/api/incidents/{id}/evidence` | Review incidents, root evidence and timeline. |
| `GET /api/incidents/{id}/changes`, `/api/incidents/{id}/impact` | Inspect captured row images and simulated exposure. |
| `GET /api/incidents/{id}/anomalies`, `/api/incidents/{id}/rolling` | Findings and transaction volume signal. |
| `GET /api/lineage`, `GET /api/lineage/{id}/projections` | Trace dependency paths and actual projected changes. |
| `GET /api/knowledge?q=...&mode=similarity` | Search historical incident signatures. `mode=text` enables full-text/fuzzy lookup in PostgreSQL. |
| `POST /api/recovery/{id}/preview`, `POST /api/recovery/{id}/execute` | Preview and explicitly approve the transaction. |
| `POST /api/models/train/{dataset_id}`, `GET /api/models/evaluations` | Queue training and read actual evaluations. |
| `GET /api/sql`, `GET /api/sql/{id}` | List or execute a bounded, predefined read-only query. |
| `GET /metrics`, `WS /api/live?after=0` | Prometheus exposition and resumable activity stream. |

List endpoints that support pagination accept `limit` from 1 to 100 and a nonnegative `offset`. Validation errors return HTTP 422, missing entities return 404, state conflicts return 409, and queued work returns 202. The application returns job state through the associated dataset or simulation resources. WebSocket clients persist the last received event ID and resubscribe with `after`. Heartbeats contain no event ID.

## Example messages

Generate a baseline at `POST /api/datasets`.

```json
{"size":"small","seed":42}
```

Run a failure at `POST /api/simulations` after the selected dataset reports `ready`.

```json
{
  "dataset_id": "<dataset-id>",
  "failures": ["duplicate_transactions"],
  "target": "auto",
  "percentage": 3,
  "severity": "high",
  "duration_minutes": 43200,
  "seed": 42,
  "propagate": true
}
```

After reviewing the dry-run response, send the returned token to `POST /api/recovery/{id}/execute`.

```json
{"preview_id":"<preview-id>","approved":true}
```

Check `GET /api/simulations/{id}` for `recovered` and its verification details.
