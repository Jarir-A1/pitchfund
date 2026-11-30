#!/bin/bash
# Database backup to S3. Runs every night through the systemd timer pitchfund-backup.timer;
# run it by hand any time (Session Manager shell):   sudo /opt/pitchfund/server/backup.sh
#
# Uploaded files are already in S3 (with versioning), so only the database is dumped here.
# The bucket deletes backups older than 30 days by itself (lifecycle rule in the stack).
set -euo pipefail
export PATH="$PATH:/snap/bin:/usr/local/bin"
cd /opt/pitchfund
# shellcheck disable=SC1091
. ./stack.env

stamp=$(date -u +%Y-%m-%dT%H%MZ)
key="backups/db/pitchfund-$stamp.dump"
# pg_dump's custom format is compressed and restores with pg_restore (see restore.sh).
docker compose exec -T db pg_dump -U pitchfund -d pitchfund -Fc \
  | aws s3 cp - "s3://$PF_BUCKET/$key" --region "$PF_REGION" --only-show-errors
echo "Backup saved: s3://$PF_BUCKET/$key"
