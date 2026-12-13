#!/bin/bash
# Installs or updates PitchFund on the AWS server.
#
# deploy/aws/deploy.ps1 runs it for you through AWS Systems Manager (Run Command), as root:
#     /opt/pitchfund/server/deploy.sh <image-tag>
# It can also be run by hand in a Session Manager shell (sudo).
#
# Steps: settings from Parameter Store -> .env, CloudFront address ranges -> .env, log in to
# ECR, pull the images, back up the database, start them, wait until the API answers, install
# the nightly backup.
set -euo pipefail

APP_DIR=/opt/pitchfund
TAG="${1:?usage: deploy.sh <image-tag>}"
export PATH="$PATH:/snap/bin:/usr/local/bin"
cd "$APP_DIR"

if [ ! -f .bootstrapped ]; then
  echo "NOT_READY: the server is still being prepared after its first boot. Try again in a few minutes."
  exit 3
fi
# shellcheck disable=SC1091
. ./stack.env
export AWS_REGION="$PF_REGION" AWS_DEFAULT_REGION="$PF_REGION"

# ---------------------------------------------------------------- 1. settings and secrets
# Every parameter under /<project>/<stage>/ becomes NAME='value' in .env (readable by root only).
umask 077
# IMAGE_TAG in Parameter Store only records the last release (for deploy.ps1 -SkipBuild); the tag
# to run always comes from the command line, so it is left out of .env.
params=$(aws ssm get-parameters-by-path --path "$PF_PARAM_PREFIX/" --recursive --with-decryption \
  --query 'Parameters[*].{n:Name,v:Value}' --output json | jq '[.[] | select(.n | endswith("/IMAGE_TAG") | not)]')
bad=$(echo "$params" | jq -r --arg q "'" '.[] | select((.v | contains($q)) or (.v | test("[\n\r]"))) | .n')
if [ -n "$bad" ]; then
  echo "These settings contain a single quote or a line break, which .env cannot hold: $bad"
  exit 4
fi
for required in SECRET_KEY POSTGRES_PASSWORD PUBLIC_BASE_URL; do
  if ! echo "$params" | jq -e --arg n "$PF_PARAM_PREFIX/$required" 'any(.[]; .n == $n)' > /dev/null; then
    echo "Missing setting $PF_PARAM_PREFIX/$required in Parameter Store (deploy.ps1 creates the secrets)."
    exit 4
  fi
done

# CloudFront's published origin-facing address ranges, so Caddy trusts X-Forwarded-For from
# CloudFront only (and every visitor's real address reaches the rate limits and audit log).
ranges=$(curl -fsS --max-time 20 https://ip-ranges.amazonaws.com/ip-ranges.json \
  | jq -r '[.prefixes[]? | select(.service == "CLOUDFRONT_ORIGIN_FACING") | .ip_prefix]
           + [.ipv6_prefixes[]? | select(.service == "CLOUDFRONT_ORIGIN_FACING") | .ipv6_prefix]
           | join(" ")' || true)
if [ -z "$ranges" ] && [ -f .env ]; then
  ranges=$(sed -n "s/^TRUSTED_PROXIES='private_ranges \(.*\)'$/\1/p" .env || true)
  echo "Warning: could not download CloudFront's address ranges; keeping the previous list."
fi

{
  echo "# Written by server/deploy.sh on $(date -u +%FT%TZ). Do not edit: change Parameter Store and redeploy."
  echo "$params" | jq -r --arg q "'" '.[] | "\(.n | split("/") | last)=\($q)\(.v)\($q)"'
  echo "PF_PROJECT='$PF_PROJECT'"
  echo "PF_REGION='$PF_REGION'"
  echo "PF_REGISTRY='$PF_REGISTRY'"
  echo "IMAGE_TAG='$TAG'"
  echo "TRUSTED_PROXIES='private_ranges ${ranges}'"
} > .env.new
mv .env.new .env
chmod 600 .env

# ---------------------------------------------------------------- 2. images
aws ecr get-login-password | docker login --username AWS --password-stdin "$PF_REGISTRY" > /dev/null
docker compose pull --quiet
# A database backup first: starting the new version applies any new migration, and some
# migrations delete data (0007 removed the old evaluation studies). No backup, no update.
if docker compose ps --services --status running 2>/dev/null | grep -qx db; then
  bash server/backup.sh || { echo "BACKUP_FAILED: the backup before the update failed, so nothing was changed."; exit 6; }
fi
docker compose up -d --remove-orphans

# ---------------------------------------------------------------- 3. wait until it answers
echo "Waiting for the API to become ready..."
ready=""
for _ in $(seq 1 60); do
  if curl -fsS --max-time 5 http://127.0.0.1/api/ready > /dev/null 2>&1; then
    ready=yes
    break
  fi
  sleep 5
done
docker compose ps --format 'table {{.Service}}\t{{.Status}}'
if [ -z "$ready" ]; then
  echo "The API did not become ready. Last log lines:"
  docker compose logs --tail 60 backend || true
  exit 5
fi
curl -fsS http://127.0.0.1/api/ready
echo

# ---------------------------------------------------------------- 4. housekeeping
# Nightly database backup to S3 (installed or refreshed on every deploy).
install -m 0644 server/pitchfund-backup.service /etc/systemd/system/pitchfund-backup.service
install -m 0644 server/pitchfund-backup.timer /etc/systemd/system/pitchfund-backup.timer
systemctl daemon-reload
systemctl enable --now pitchfund-backup.timer > /dev/null
# Old images: keep only what the running containers use (older versions stay in ECR).
docker image prune -af > /dev/null || true
echo "$TAG" > deployed-tag
echo "DEPLOYED $TAG"
