#!/usr/bin/env bash
# Start the web app locally on :3000. The API must run on :8000.
set -euo pipefail
cd "$(dirname "$0")/../frontend"
[ -d node_modules ] || npm install
npm run dev
