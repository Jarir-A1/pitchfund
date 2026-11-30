# Start the backend locally (PowerShell): database migrations, the background worker in a
# second window, then the Flask API on :8000 in this window (it reloads when you edit code).
# Needs PostgreSQL with pgvector on localhost:5433 (.\scripts\dev-db.ps1) and backend\.env
# (copy backend\.env.example and set BOOTSTRAP_ADMIN_PASSWORD for the first administrator).
$ErrorActionPreference = "Stop"
$backend = (Resolve-Path (Join-Path $PSScriptRoot "..\backend")).Path
Set-Location $backend
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "Created backend\.env from .env.example - set BOOTSTRAP_ADMIN_PASSWORD in it." }
uv sync --extra s3
uv run alembic upgrade head

# The worker reads uploaded proposals and runs the Pitch Coach and the AI Judge.
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$backend'; `$host.UI.RawUI.WindowTitle = 'PitchFund worker'; uv run --no-sync python -m app.worker"

# Flask's development server (gunicorn is used in Docker and on servers; it does not run on Windows).
uv run --no-sync flask --app app:create_app run --debug --port 8000
