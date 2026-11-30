#!/usr/bin/env bash
# Updates a running server to the newest code and restarts it. A database backup is taken
# first; database migrations run automatically when the backend container starts.
# (On AWS use deploy/aws/deploy.ps1 instead.)
#
#   bash deploy/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if docker compose ps --status running --services 2>/dev/null | grep -qx db; then
  echo "==> Backing up the database before the update"
  bash deploy/backup.sh
fi

if [ -d .git ]; then
  echo "==> Getting the newest code"
  git pull --ff-only
fi

profile=()
if grep -qE "^DOMAIN='?[^'[:space:]]+" .env 2>/dev/null; then profile=(--profile https); fi

echo "==> Rebuilding and restarting"
docker compose "${profile[@]}" up -d --build
docker image prune -f >/dev/null

echo "==> Status"
docker compose "${profile[@]}" ps
