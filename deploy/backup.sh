#!/usr/bin/env bash
# Backs up the PitchFund database and uploaded files from a running Docker Compose stack.
#
#   bash deploy/backup.sh            -> backups/pitchfund-<date>.dump and uploads-<date>.tar.gz
#
# Restore (on the same or a new server, with the stack running):
#   docker compose exec -T db pg_restore -U pitchfund -d pitchfund --clean --if-exists < backups/pitchfund-<date>.dump
#   docker compose cp backups/uploads-<date>.tar.gz backend:/tmp/uploads.tar.gz
#   docker compose exec backend tar -xzf /tmp/uploads.tar.gz -C /app/data
# Keep backups somewhere else too (download them, or copy them to S3 / Azure Blob storage).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p backups
stamp=$(date +%Y%m%d-%H%M%S)

echo "==> Database"
docker compose exec -T db pg_dump -U pitchfund -d pitchfund --format=custom > "backups/pitchfund-$stamp.dump"

echo "==> Uploaded files"
docker compose exec -T backend tar -czf - -C /app/data uploads > "backups/uploads-$stamp.tar.gz"

ls -lh "backups/pitchfund-$stamp.dump" "backups/uploads-$stamp.tar.gz"
echo "Backup finished."
