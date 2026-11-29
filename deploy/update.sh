#!/usr/bin/env bash
# Updates a running server to the newest code and restarts it. Database migrations run
# automatically when the backend container starts.
#
#   bash deploy/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."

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
