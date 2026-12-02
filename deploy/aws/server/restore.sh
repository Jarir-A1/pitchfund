#!/bin/bash
# Restores the database from a backup in S3. THIS REPLACES ALL CURRENT DATA.
#
#   sudo /opt/pitchfund/server/restore.sh                         lists the backups
#   sudo /opt/pitchfund/server/restore.sh <key>                   asks you to type RESTORE
#   sudo /opt/pitchfund/server/restore.sh <key> --yes             no question (scripts)
#
# <key> looks like backups/db/pitchfund-2026-12-01T1900Z.dump
set -euo pipefail
export PATH="$PATH:/snap/bin:/usr/local/bin"
cd /opt/pitchfund
# shellcheck disable=SC1091
. ./stack.env

if [ $# -eq 0 ]; then
  echo "Backups in s3://$PF_BUCKET/backups/db/ (newest last):"
  aws s3 ls "s3://$PF_BUCKET/backups/db/" --region "$PF_REGION"
  exit 0
fi
key="$1"
if [ "${2:-}" != "--yes" ]; then
  read -r -p "Type RESTORE to replace the current database with $key: " answer
  [ "$answer" = "RESTORE" ] || { echo "Cancelled."; exit 1; }
fi

echo "Safety copy of the current database first..."
/opt/pitchfund/server/backup.sh
# Both the API and the worker write to the database: stop both while it is replaced.
docker compose stop backend worker
aws s3 cp "s3://$PF_BUCKET/$key" - --region "$PF_REGION" \
  | docker compose exec -T db pg_restore -U pitchfund -d pitchfund --clean --if-exists --no-owner
docker compose start backend worker
echo "Restored $key. The API and the worker are starting again."
