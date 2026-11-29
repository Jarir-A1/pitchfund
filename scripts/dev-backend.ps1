# Start the API locally (PowerShell): database migrations, then the server on :8000.
# Needs PostgreSQL with pgvector on localhost:5433 (scripts\dev-db-windows.ps1) and backend\.env
# (copy backend\.env.example and set BOOTSTRAP_ADMIN_PASSWORD for the first administrator).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\backend")
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "Created backend\.env from .env.example - set BOOTSTRAP_ADMIN_PASSWORD in it." }
uv sync --extra s3
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
