#!/usr/bin/env bash
# Start the backend locally (macOS/Linux/WSL): database migrations, the background worker in the
# background (log: backend/worker.log), then the Flask API on :8000 (reloads when you edit code).
# Needs PostgreSQL with pgvector on localhost:5433 (bash scripts/dev-db.sh) and backend/.env
# (copy backend/.env.example and set BOOTSTRAP_ADMIN_PASSWORD for the first administrator).
set -euo pipefail
cd "$(dirname "$0")/../backend"
[ -f .env ] || { cp .env.example .env; echo "Created backend/.env from .env.example - set BOOTSTRAP_ADMIN_PASSWORD in it."; }
uv sync --extra s3
uv run alembic upgrade head

# The worker reads uploaded proposals and runs the Pitch Coach and the AI Judge.
uv run --no-sync python -m app.worker > worker.log 2>&1 &
worker_pid=$!
trap 'kill "$worker_pid" 2>/dev/null || true' EXIT
echo "Worker started (pid $worker_pid, log backend/worker.log)."

uv run --no-sync flask --app app:create_app run --debug --port 8000
