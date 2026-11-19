#!/usr/bin/env bash
# Start the API locally (macOS/Linux/WSL): migrations, demo data, then the server on :8000.
set -euo pipefail
cd "$(dirname "$0")/../backend"
uv sync --extra s3
uv run alembic upgrade head
uv run python -m app.cli seed
uv run uvicorn app.main:app --reload --port 8000
