# Local PostgreSQL 17 + pgvector for development and the test suite (PowerShell), in Docker.
#   .\scripts\dev-db.ps1          start it (creates it the first time)
#   .\scripts\dev-db.ps1 -Stop    stop it (the data is kept in a Docker volume)
#   .\scripts\dev-db.ps1 -Reset   delete it and its data, then start a fresh one
# Port 5433, user postgres, password postgres (local development only), database pitchfund.
param([switch]$Stop, [switch]$Reset)
$ErrorActionPreference = "Continue"
$name = "pitchfund-devdb"

if ($Stop) { docker stop $name | Out-Null; Write-Host "Stopped $name."; exit 0 }
if ($Reset) { docker rm -f $name 2>$null | Out-Null; docker volume rm "$name-data" 2>$null | Out-Null }

$exists = docker ps -a --filter "name=^$name$" --format "{{.Names}}"
if (-not $exists) {
  docker run -d --name $name --restart unless-stopped -p 5433:5432 `
    -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=pitchfund `
    -v "${name}-data:/var/lib/postgresql/data" pgvector/pgvector:pg17 | Out-Null
} else {
  docker start $name | Out-Null
}
for ($i = 0; $i -lt 30; $i++) {
  docker exec $name pg_isready -U postgres 2>$null | Out-Null
  if ($LASTEXITCODE -eq 0) { break }
  Start-Sleep -Seconds 1
}
docker exec $name psql -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='pitchfund'" 2>$null | Out-String | ForEach-Object {
  if ($_.Trim() -ne "1") { docker exec $name psql -U postgres -c "CREATE DATABASE pitchfund" | Out-Null }
}
Write-Host "PostgreSQL + pgvector is running on localhost:5433 (database pitchfund, user postgres, password postgres)."
