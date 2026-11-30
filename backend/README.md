# PitchFund API (Flask)

The server side of PitchFund: accounts and roles, campaigns and their lifecycle, the virtual
dollar ledger, the RAG pipeline (extraction, sanitising, chunking, local embeddings, hybrid
retrieval), the hint-only Pitch Coach, the evidence-gated AI Judge, awards, the integrity report,
the evaluation lab and the audit chain. Python 3.12, Flask 3 (async views) with flask-openapi3,
PostgreSQL 16/17 with pgvector.

## Run it on your computer (without Docker)

```bash
cp .env.example .env          # set BOOTSTRAP_ADMIN_PASSWORD (first administrator)
uv sync --extra s3
uv run alembic upgrade head   # creates or updates the database
uv run flask --app app:create_app run --debug --port 8000   # the API (development server)
uv run python -m app.worker   # the background worker, in a second terminal
```

The worker reads uploaded proposals, runs the AI Judge and sends emails. For a quick single
terminal set `RUN_WORKER_IN_PROCESS=true` in `.env` instead: the API then runs the job loop in
a background thread (development only).

API documentation: http://localhost:8000/api/docs (off in production unless
`API_DOCS_ENABLED=true`). On Windows, `..\scripts\dev-db.ps1` starts a local PostgreSQL with
pgvector on port 5433 and `..\scripts\dev-backend.ps1` runs the steps above.

## How it runs in production

```bash
gunicorn "app:create_app()" --bind 0.0.0.0:8000 --worker-class gthread --workers 2 --threads 8
python -m app.worker
```

`docker-entrypoint.sh` runs these as the `api` and `worker` roles of one image (and `migrate`
for `alembic upgrade head`). Notes:

* **Async views.** Flask runs every `async def` view in its own short-lived event loop, so API
  processes use a NullPool database engine: each request opens one connection and closes it
  at the end (`app/db/session.py`). The worker keeps one event loop and a small pool.
* **Live updates by polling.** Browsers poll `GET /api/campaigns/{id}/pulse` every few
  seconds: per-viewer counters that move when something changes (`app/services/pulse.py`).
* **Worker health.** The worker writes `WORKER_HEARTBEAT_FILE` (default
  `/tmp/pf-worker-alive`) every 5 seconds; a health check reads its age.
* **AWS Lambda ready.** `app/lambda_handlers.py` has `sqs_handler` (runs the jobs named in an
  SQS batch), `scheduled_handler` (clean-up) and `migrate_handler`. With `JOB_DISPATCH=sqs`
  and `SQS_QUEUE_URL`, every queued job is also sent to SQS after its transaction commits.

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
uv run pytest            # 750+ tests against a real PostgreSQL (see tests/conftest.py)
```

The tests create and drop their own database (`pitchfund_test`, or `PF_TEST_DB`) on the server
given by `PF_TEST_PG_HOST` / `PF_TEST_PG_PORT` (default localhost:5433, user/password
`postgres`). They call the real HTTP API in-process: the Flask app behind asgiref's
`WsgiToAsgi`, through `httpx.ASGITransport`.

## Where things are

```
app/__init__.py     create_app(): the Flask application factory (gunicorn "app:create_app()")
app/web/            the web layer: blueprints per area, request scope (user + RLS transaction),
                    error format, CSRF/CORS/body limit/client address, OpenAPI document
app/services/       business rules (ledger, lifecycle, judge, coach, awards, pulse, ...)
app/rag/            extract -> sanitise -> chunk -> embed -> retrieve (IR 3.7)
app/ai/             model presets, provider clients, prompts, Coach filter, Judge evidence gate
app/evaluation/     statistics, the retrieval benchmark and its saved results
app/worker/         the Postgres job queue, the worker process, clean-up, SQS dispatch
app/lambda_handlers.py   AWS Lambda entry points (SQS worker, schedule, migrations)
migrations/         Alembic migrations; security_sql.py holds RLS, triggers and the audit chain
tests/              pytest suite (real PostgreSQL)
```
