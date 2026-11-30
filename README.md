# PitchFund

**A simulated crowdfunding platform with an AI-based Coach and Judge for business pitches.**
Final Year Project, BSc (Hons) Computer Science (Artificial Intelligence), Asia Pacific University.

Student teams pitch their business ideas to classmates and invited alumni, who back them with
virtual dollars. While the campaign is open, a **hint-only Pitch Coach** tells each team which
rubric criteria its draft does not yet address, and never writes the work for them. After the
campaign locks, an **evidence-cited AI Judge** scores every criterion. Each score comes with two
verbatim quotations, one from the rubric and one from the team's own proposal, and a
deterministic gate checks them character by character. The **lecturer confirms** the proposed
awards before anything is published.

```mermaid
flowchart LR
  subgraph Browser
    UI[Angular 22 · Liquid Glass UI<br/>TypeScript · Signals · Tailwind]
  end
  UI -- "/api/* (same origin, httpOnly cookie)<br/>pulse check every 4 s" --> API
  subgraph Server["Server (AWS EC2 today, Lambda-ready)"]
    API[Flask 3 API · gunicorn<br/>Python 3.12]
    W[Worker process<br/>Postgres job queue]
    E[Local embeddings<br/>bge-small, ONNX]
  end
  API --> DB[(PostgreSQL 17 + pgvector<br/>RLS · triggers · audit chain · JSONB)]
  W --> DB
  W --- E
  W -- Coach --> C[Gemini 3.8 Flash · Amazon Nova 2 Lite<br/>gpt-6-luna · Qwen on Groq]
  W -- Judge --> J[gpt-oss-120b on Groq · Claude Haiku 5.5<br/>on Bedrock or Anthropic]
  API -- files --> S3[(S3 or local disk)]
```

## What makes it trustworthy (the IR's design commitments)

| Guarantee | How it is enforced |
|---|---|
| A lecturer can never see another lecturer's cohort (NFR1) | PostgreSQL row-level security; every request runs as a restricted role |
| Virtual dollars can never go negative or over the cap, even under concurrency (NFR2) | Append-only ledger + validation trigger that locks the campaign and wallet rows |
| No score without verifiable evidence (FR23, FR24) | Evidence gate in Python **and** a database trigger that re-checks the quote at its offsets |
| No award published without a human (FR29) | Database CHECK constraint: `published_at` requires `confirmed_by` |
| The system that advises a team never ranks it (NFR3) | Coach and Judge use models from different families; the Judge refuses to run otherwise |
| Every score, override, investment and publication is recorded (FR31) | Hash-chained, append-only audit log with a "verify chain" button |
| Prompt injection in proposals is neutralised (NFR7) | Hidden text and invisible Unicode stripped at extraction, instruction-like spans removed, data delimited |
| A model outage never fails a campaign (NFR14) | Durable job queue; rate limits make a run wait (Retry-After), never fail |

## Quick start with Docker

```bash
cp .env.example .env      # then set SECRET_KEY, POSTGRES_PASSWORD and BOOTSTRAP_ADMIN_PASSWORD
docker compose up -d --build
```

Open http://localhost:3000 and sign in with `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD`.
The database starts empty: the administrator adds lecturers, lecturers create campaigns and
invite students and investors. Four containers run: `db`, `backend` (the Flask API),
`worker` (jobs: proposals, the Coach, the Judge, emails) and `frontend` (Caddy + Angular).

**Without Docker** (Windows): `scripts\dev-db.ps1` (PostgreSQL in Docker), `scripts\dev-backend.ps1`
(API + worker) and `scripts\dev-frontend.ps1`, then open http://localhost:3000.

## AI (optional, add it any time)

Without any key the built-in **offline** Coach and Judge run: transparent rules, clearly labelled
on screen, so every feature works. Then choose with `AI_PRESET` in `.env`:

| Preset | Pitch Coach | AI Judge | Needs |
|---|---|---|---|
| `free` / `auto` | Gemini 3.8 Flash | gpt-oss-120b on Groq | `GEMINI_API_KEY`, `GROQ_API_KEY` (free tiers) |
| `bedrock` | Amazon Nova 2 Lite | Claude Haiku 5.5 | AWS role or `aws login`; billed per use |
| `paid` | gpt-6-luna (OpenAI) | Claude Haiku 5.5 (Anthropic) | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` |

The Coach and the Judge must come from different model families (NFR3). **Admin → System status**
shows the active models and has a *Test connection* button.

## Email

`EMAIL_BACKEND=console` (default) sends nothing: invitation links appear on screen for staff, and the
administrator finds verification and password-reset links under **System status → Email outbox**
(kept in the database, encrypted, for 7 days). For real email set `EMAIL_BACKEND=smtp` or `resend`.

## Deploying

| Where | How |
|---|---|
| **AWS** (recommended): EC2 t3.micro + CloudFront HTTPS + S3 + ECR + Parameter Store | `deploy/aws/` (CloudFormation template, `deploy.ps1`, `set-secret.ps1`); see `deploy/aws/README.md` |
| Any Ubuntu server (Azure VM, Hostinger VPS, ...) | `bash deploy/server-setup.sh`, `bash deploy/configure.sh`, then `docker compose --profile https up -d --build` |
| AWS Lambda later | the same image (AWS Lambda Web Adapter inside), `app/lambda_handlers.py` for SQS jobs, `JOB_DISPATCH=sqs` |

The step-by-step guide with screenshots is in the project's `docs` folder next to this repository.

## Tests

```bash
cd backend  && uv run ruff check app tests && uv run pytest     # 800+ tests, real PostgreSQL (scripts/dev-db)
cd frontend && npm run typecheck && npm run build
cd e2e      && npm ci && npx playwright test                       # the whole journey in a browser
```

The end-to-end test (`e2e/`) runs the TST101 test campaign against a running site: admin,
lecturer, two teams, an investor, the Coach, investing, the Judge, review, publication,
privacy, audit and password reset. Set `PF_BASE_URL`, `PF_ADMIN_EMAIL` and `PF_ADMIN_PASSWORD`
to point it at another server.

## Repository layout

```
backend/    Flask app (app/web = HTTP layer, services, rag, ai, worker, db), Alembic migrations,
            tests/, docker-entrypoint.sh (roles: api | worker | migrate)
frontend/   Angular app (src/app/pages routes, src/app/ui glass design system, src/app/core API client)
e2e/        Playwright end-to-end test of the whole journey, with the test campaign's files
deploy/     aws/ (CloudFormation, deploy scripts, server scripts), generic server scripts, HTTPS Caddyfile
scripts/    local development helpers (Windows PowerShell and bash)
docker-compose.yml · .github/workflows/ci.yml · .env.example
```
