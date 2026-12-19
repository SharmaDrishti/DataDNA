#!/usr/bin/env bash
# Run the full verification in a Terminal with access to Docker Desktop.
set -euo pipefail
cd "$(dirname "$0")/.."

export PATH="/Applications/Docker.app/Contents/Resources/bin:$HOME/.docker/bin:$PATH"
python_bin=".venv/bin/python"
if ! docker info --format 'Docker Engine {{.ServerVersion}}'; then
  echo "Run this command in macOS Terminal with Docker Desktop running." >&2
  exit 1
fi
docker compose version
if [[ ! -x "$python_bin" ]]; then
  python3 -m venv .venv
fi
if ! "$python_bin" -c 'import httpx, playwright, psycopg2, pytest, sqlalchemy, torch' 2>/dev/null; then
  "$python_bin" -m pip install -e '.[dev,browser]'
fi

"$python_bin" scripts/configure.py
set -a
source .env
set +a
export DATADNA_POSTGRES_DSN="postgresql+psycopg2://datadna:${DATADNA_DB_PASSWORD}@127.0.0.1:${DATADNA_DB_PORT:-55432}/datadna"
export DATADNA_POSTGRES_API="http://127.0.0.1:${DATADNA_API_PORT:-8000}"

docker compose --profile observability up -d --build --wait --wait-timeout 300
docker compose --profile observability ps
curl -fsS --retry 12 --retry-all-errors --retry-delay 1 --output /dev/null \
  "http://127.0.0.1:${DATADNA_PROMETHEUS_PORT:-9090}/-/ready"
curl -fsS --retry 12 --retry-all-errors --retry-delay 1 --output /dev/null \
  "http://127.0.0.1:${DATADNA_GRAFANA_PORT:-3000}/api/health"
echo "Prometheus and Grafana responded to health checks."

PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$python_bin" -m pytest -q -m postgres
browser_args=(--url "http://127.0.0.1:${DATADNA_WEB_PORT:-8080}")
chrome="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [[ -x "$chrome" ]]; then
  browser_args+=(--chrome "$chrome")
else
  "$python_bin" -m playwright install chromium
fi
"$python_bin" -m scripts.browser_demo "${browser_args[@]}"
echo "Verification passed. See docs/screenshots/ for the browser captures."
