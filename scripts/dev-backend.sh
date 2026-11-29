#!/usr/bin/env bash
# Start the API locally (macOS/Linux/WSL): database migrations, then the server on :8000.
# Needs PostgreSQL with pgvector (see backend/.env for DATABASE_URL) and backend/.env
# (copy backend/.env.example and set BOOTSTRAP_ADMIN_PASSWORD for the first administrator).
set -euo pipefail
cd "$(dirname "$0")/../backend"
[ -f .env ] || { cp .env.example .env; echo "Created backend/.env from .env.example - set BOOTSTRAP_ADMIN_PASSWORD in it."; }
uv sync --extra s3
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
