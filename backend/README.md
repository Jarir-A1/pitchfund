# PitchFund API (FastAPI)

The server side of PitchFund: accounts and roles, campaigns and their lifecycle, the virtual
dollar ledger, the RAG pipeline (extraction, sanitising, chunking, local embeddings, hybrid
retrieval), the hint-only Pitch Coach, the evidence-gated AI Judge, awards, the integrity report,
the evaluation lab and the audit chain. Python 3.12, PostgreSQL 16/17 with pgvector.

## Run it on your computer (without Docker)

```bash
cp .env.example .env          # set BOOTSTRAP_ADMIN_PASSWORD (first administrator)
uv sync --extra s3
uv run alembic upgrade head   # creates or updates the database
uv run uvicorn app.main:app --reload --port 8000
```

API documentation: http://localhost:8000/api/docs. On Windows, `..\scripts\dev-db-windows.ps1`
starts a local PostgreSQL with pgvector on port 5433 and `..\scripts\dev-backend.ps1` runs the
steps above.

## Operator commands

```bash
uv run python -m app.cli create-admin --email you@apu.edu.my --name "Your Name"
uv run python -m app.cli reset-data --yes     # delete ALL data and uploads (keeps the schema)
uv run python -m app.cli migrate-check        # exit 1 if the database needs a migration
uv run python -m app.evaluation.retrieval_benchmark   # re-run the retrieval benchmark
```

In Docker, run the same commands without `uv run`, e.g.
`docker compose exec backend python -m app.cli create-admin --email ... --name ...`.

## Tests

```bash
uv run ruff check app tests
uv run pytest            # 600+ tests against a real PostgreSQL (see tests/conftest.py)
```

The tests create and drop their own database (`pitchfund_test`) on the server given by
`PF_TEST_PG_HOST` / `PF_TEST_PG_PORT` (default localhost:5433, user/password `postgres`).

## Where things are

```
app/api/routes/     one module per area (auth, admin, campaigns, teams, coach, judging, ...)
app/services/       business rules (ledger, lifecycle, judge, coach, awards, bootstrap, ...)
app/rag/            extract -> sanitise -> chunk -> embed -> retrieve (IR 3.7)
app/ai/             model presets, provider clients, prompts, Coach filter, Judge evidence gate
app/evaluation/     statistics, the retrieval benchmark and its saved results
app/worker/         the Postgres job queue (proposal ingestion, judging runs)
migrations/         Alembic migrations; security_sql.py holds RLS, triggers and the audit chain
tests/              pytest suite (real PostgreSQL)
```
