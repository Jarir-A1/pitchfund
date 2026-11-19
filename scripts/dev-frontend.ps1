# Start the web app locally (PowerShell) on :3000. The API must run on :8000.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\frontend")
if (-not (Test-Path "node_modules")) { npm install }
npm run dev
