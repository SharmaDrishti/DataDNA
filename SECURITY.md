# Local laboratory security

DataDNA synthesizes its own baseline and applies failures inside simulation-scoped tables. Set `DATABASE_URL` only to a dedicated DataDNA database you control. The Compose DB, API, web, Prometheus, and Grafana ports bind to loopback. The stack is intended for one local operator.

- Baseline foreign keys, typed amounts, and validation protect clean product, inventory, order, and financial relationships.
- PostgreSQL blocks updates, deletes, and truncation of the audit and ground-truth tables through triggers. The SQLite profile blocks update and delete.
- Recovery execution requires a boolean approval and a preview scoped to the same incident. The worker rechecks the preview digest and validates restored values within the database transaction.
- The SQL endpoint accepts catalog IDs and bound parameters. PostgreSQL reduces privileges to a non-login read-only reader role for execution. There is no general-purpose query editor.
- The WebSocket checks same-origin when the client sends an Origin header. Its activity IDs enable reconnect and backfill.
- `.env`, runtime databases and trained artifacts are ignored. The configuration script creates random local credentials and never overwrites an existing file.
- Use [`.env.example`](.env.example) to share port settings. Keep credential values in your local `.env`.
- Use only model artifacts created by the local worker. The model artifact directory is not an upload target.

The Compose bootstrap identity is privileged to create extensions, publications, and replication slots. Do not expose this developer configuration as a public service. A shared deployment needs authenticated RBAC, CSRF defenses, authorization at the dataset level, separated runtime identities, database privilege hardening, network ACLs, and remote backup policies.
