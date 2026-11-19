#!/bin/sh
# Container start: apply database migrations, then serve the API.
# Demo data is seeded on first start when SEED_ON_STARTUP=true (see app/seed).
set -e
echo "Applying database migrations..."
alembic upgrade head
echo "Starting PitchFund API on port ${PORT:-8000}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*'
