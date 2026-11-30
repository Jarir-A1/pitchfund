#!/usr/bin/env bash
# Creates the .env file for a server deployment by asking a few questions.
#
#   bash deploy/configure.sh
#
# It generates strong random values for SECRET_KEY and POSTGRES_PASSWORD, sets the site
# address (HTTPS with a domain name, or plain HTTP on port 3000 for a quick test), and the
# first administrator. AI keys stay empty: add them to .env later and restart.
set -euo pipefail
umask 077   # every file this script writes is readable by you only (.env holds secrets)
cd "$(dirname "$0")/.."

if [ ! -f .env.example ]; then
  echo "Run this from the PitchFund folder (the one with docker-compose.yml)." >&2
  exit 1
fi
if [ -f .env ]; then
  read -r -p ".env already exists. Replace it? A backup is kept. [y/N] " answer
  case "$answer" in [yY]*) ;; *) echo "Nothing changed."; exit 0 ;; esac
  cp .env ".env.backup-$(date +%Y%m%d-%H%M%S)"
  # Only this project's database volume counts (docker-compose.yml sets name: pitchfund).
  if docker volume ls -q 2>/dev/null | grep -qx "pitchfund_pgdata"; then
    echo "Note: the database already exists. It keeps the POSTGRES_PASSWORD it was created with,"
    echo "so this script copies the old password instead of making a new one."
    # '|| true': under 'set -e' a grep that finds nothing must not end the script silently.
    old_db_password=$(grep -E '^POSTGRES_PASSWORD=' .env | head -1 | cut -d= -f2- | sed "s/^'//; s/'$//" || true)
  fi
fi
cp .env.example .env
chmod 600 .env

# set_env KEY VALUE: replace the KEY= line (or add it). Values are single-quoted so Docker
# Compose takes them literally (no $ expansion); a single quote inside a value is therefore
# not allowed and is refused here (for example a name such as O'Brien: type OBrien).
set_env() {
  if [[ "$2" == *"'"* ]]; then
    echo "The value for $1 may not contain the ' character. Please run the script again." >&2
    exit 1
  fi
  KEY="$1" VALUE="'$2'" awk '
    BEGIN { done = 0 }
    $0 ~ "^" ENVIRON["KEY"] "=" { print ENVIRON["KEY"] "=" ENVIRON["VALUE"]; done = 1; next }
    { print }
    END { if (!done) print ENVIRON["KEY"] "=" ENVIRON["VALUE"] }
  ' .env > .env.tmp && mv .env.tmp .env
}

random_hex() { openssl rand -hex "$1"; }

echo
echo "== Site address =="
echo "With a domain name (recommended) the site gets free automatic HTTPS."
echo "Without one, it runs on http://<server-ip>:3000 (fine for a quick test only)."
read -r -p "Domain name (e.g. pitchfund.example.com, or 1-2-3-4.sslip.io), empty for none: " domain
domain=$(echo "$domain" | tr -d '[:space:]' | sed -E 's#^https?://##; s#/.*$##')
if [ -n "$domain" ]; then
  set_env DOMAIN "$domain"
  set_env PUBLIC_BASE_URL "https://$domain"
  set_env COOKIE_SECURE "true"
  set_env WEB_BIND "127.0.0.1"
  start_command="docker compose --profile https up -d --build"
  site="https://$domain"
else
  read -r -p "The server's public IP address (from your cloud dashboard): " ip
  ip=$(echo "$ip" | tr -d '[:space:]')
  set_env DOMAIN ""
  set_env PUBLIC_BASE_URL "http://$ip:3000"
  set_env COOKIE_SECURE "false"
  set_env WEB_BIND "0.0.0.0"
  start_command="docker compose up -d --build"
  site="http://$ip:3000"
fi

echo
echo "== First administrator =="
read -r -p "Administrator email: " admin_email
read -r -p "Administrator name: " admin_name
while true; do
  read -r -s -p "Administrator password (8+ characters, letters and numbers): " admin_password; echo
  read -r -s -p "Repeat the password: " admin_password2; echo
  if [ "$admin_password" != "$admin_password2" ]; then echo "The passwords do not match. Try again."; continue; fi
  if [ ${#admin_password} -lt 8 ]; then echo "Use at least 8 characters."; continue; fi
  if ! [[ "$admin_password" =~ [A-Za-z] && "$admin_password" =~ [0-9] ]]; then echo "Use letters and numbers."; continue; fi
  if [[ "$admin_password" == *"'"* ]]; then echo "Please do not use the ' character."; continue; fi
  break
done
set_env BOOTSTRAP_ADMIN_EMAIL "$admin_email"
set_env BOOTSTRAP_ADMIN_NAME "$admin_name"
set_env BOOTSTRAP_ADMIN_PASSWORD "$admin_password"

set_env SECRET_KEY "$(random_hex 32)"
set_env POSTGRES_PASSWORD "${old_db_password:-$(random_hex 24)}"

chmod 600 .env
echo
echo "Saved .env (only you can read it)."
echo
echo "Start PitchFund with:"
echo "  $start_command"
echo "The first build takes 5-15 minutes. Then open $site and sign in as $admin_email."
echo "After that first sign-in you may delete the BOOTSTRAP_ADMIN_PASSWORD line from .env."
