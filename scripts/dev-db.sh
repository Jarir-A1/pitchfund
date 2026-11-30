#!/usr/bin/env bash
# Local PostgreSQL 17 + pgvector for development and the test suite, in Docker.
#   bash scripts/dev-db.sh          start it (creates it the first time)
#   bash scripts/dev-db.sh stop     stop it (the data is kept in a Docker volume)
#   bash scripts/dev-db.sh reset    delete it and its data, then start a fresh one
# Port 5433, user postgres, password postgres (local development only), database pitchfund.
set -euo pipefail
name=pitchfund-devdb
case "${1:-start}" in
  stop) docker stop "$name" >/dev/null; echo "Stopped $name."; exit 0 ;;
  reset) docker rm -f "$name" >/dev/null 2>&1 || true; docker volume rm "$name-data" >/dev/null 2>&1 || true ;;
esac
if [ -z "$(docker ps -a --filter "name=^${name}$" --format '{{.Names}}')" ]; then
  docker run -d --name "$name" --restart unless-stopped -p 5433:5432 \
    -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=pitchfund \
    -v "${name}-data:/var/lib/postgresql/data" pgvector/pgvector:pg17 >/dev/null
else
  docker start "$name" >/dev/null
fi
for _ in $(seq 1 30); do docker exec "$name" pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done
if [ "$(docker exec "$name" psql -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='pitchfund'")" != "1" ]; then
  docker exec "$name" psql -U postgres -c "CREATE DATABASE pitchfund" >/dev/null
fi
echo "PostgreSQL + pgvector is running on localhost:5433 (database pitchfund, user postgres, password postgres)."
