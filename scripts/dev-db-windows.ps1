# Local PostgreSQL 16 + pgvector for Windows WITHOUT Docker (uses Anaconda/Miniconda).
# Usage (PowerShell):  .\scripts\dev-db-windows.ps1          -> install (first time) and start
#                      .\scripts\dev-db-windows.ps1 -Stop    -> stop the database
# Data lives in %USERPROFILE%\.pitchfund (outside the project). Port 5433, user/password postgres.
param([switch]$Stop)
$ErrorActionPreference = "Stop"
$root = Join-Path $env:USERPROFILE ".pitchfund"
$envDir = Join-Path $root "pgenv"
$data = Join-Path $root "pgdata"
$bin = Join-Path $envDir "Library\bin"
$log = Join-Path $root "postgres.log"

if ($Stop) { & "$bin\pg_ctl.exe" -D $data stop; exit 0 }

if (-not (Test-Path "$bin\postgres.exe")) {
  $conda = (Get-Command conda -ErrorAction SilentlyContinue).Source
  if (-not $conda) { $conda = Join-Path $env:USERPROFILE "anaconda3\Scripts\conda.exe" }
  if (-not (Test-Path $conda)) { throw "conda was not found. Install Miniconda, or use Docker Desktop instead." }
  New-Item -ItemType Directory -Force $root | Out-Null
  Write-Host "Installing PostgreSQL 16 + pgvector into $envDir (one time, a few minutes)..."
  & $conda create -y -p $envDir -c conda-forge --override-channels "postgresql=16.15" "pgvector=0.8.6"
}
if (-not (Test-Path "$data\PG_VERSION")) {
  $pw = Join-Path $root "pw.txt"; Set-Content -Path $pw -Value "postgres" -NoNewline
  & "$bin\initdb.exe" -D $data -U postgres --auth=scram-sha-256 --pwfile=$pw -E UTF8 --locale=C
  Remove-Item $pw
}
& "$bin\pg_ctl.exe" -D $data -l $log -o "-p 5433" status *> $null
if ($LASTEXITCODE -ne 0) { Start-Process -WindowStyle Hidden -FilePath "$bin\pg_ctl.exe" -ArgumentList @("-D", "`"$data`"", "-l", "`"$log`"", "-o", "`"-p 5433`"", "start"); Start-Sleep 4 }
$env:PGPASSWORD = "postgres"
$exists = & "$bin\psql.exe" -h localhost -p 5433 -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='pitchfund'"
if ($exists -ne "1") { & "$bin\psql.exe" -h localhost -p 5433 -U postgres -c "CREATE DATABASE pitchfund" | Out-Null }
Write-Host "PostgreSQL is running on localhost:5433 (database pitchfund, user postgres, password postgres)."
