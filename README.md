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
    UI[Angular 22 app<br/>TypeScript · Signals · Tailwind]
  end
  UI -- "/api/* (same origin, httpOnly cookie)" --> API
  subgraph Server
    API[FastAPI · Python 3.12]
    W[Job worker<br/>Postgres queue]
    E[Local embeddings<br/>bge-small, ONNX]
  end
  API --> DB[(PostgreSQL 17 + pgvector<br/>RLS · triggers · audit chain)]
  W --> DB
  API -. SSE live funding .-> UI
  W -- Coach --> C[Small fast model<br/>gpt-6-luna / Gemini Flash]
  W -- Judge --> J[Reasoning model<br/>Claude Haiku 5.5 / gpt-oss-120b]
```

## What makes it trustworthy (the IR's design commitments)

| Guarantee | How it is enforced |
|---|---|
| A lecturer can never see another lecturer's cohort (NFR1) | PostgreSQL row-level security; every request runs as a restricted role |
| Virtual dollars can never go negative or over the cap, even under concurrency (NFR2) | Append-only ledger + validation trigger that locks the wallet row |
| No score without verifiable evidence (FR23, FR24) | Evidence gate in Python **and** a database trigger that re-checks the quote at its offsets |
| No award published without a human (FR29) | Database CHECK constraint: `published_at` requires `confirmed_by` |
| The system that advises a team never ranks it (NFR3) | Coach and Judge use models from different families; the Judge refuses to run otherwise |
| Every score, override, investment and publication is recorded (FR31) | Hash-chained, append-only audit log with a "verify chain" button |
| Prompt injection in proposals is neutralised (NFR7) | Hidden text stripped at extraction, instruction-like spans removed, data delimited |

## Quick start with Docker

```bash
cp .env.example .env      # then set BOOTSTRAP_ADMIN_PASSWORD (and SECRET_KEY, POSTGRES_PASSWORD)
docker compose up -d --build
```

Open http://localhost:3000 and sign in with `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD`.
The database starts empty: the administrator adds lecturers, lecturers create campaigns and
invite students and investors. The first build takes 5 to 15 minutes.

**Without Docker** (Windows): `scripts\dev-db-windows.ps1`, `scripts\dev-backend.ps1` and
`scripts\dev-frontend.ps1`, then open http://localhost:3000 (see `backend/README.md`).

## AI keys (optional, add them any time)

Without any key, the built-in **offline** Coach and Judge run: transparent rules, clearly labelled
on screen, so every feature works. Add keys to `.env` and restart; the real models take over:

| Role | Paid option | Free option |
|---|---|---|
| Pitch Coach | `OPENAI_API_KEY` (gpt-6-luna) | `GEMINI_API_KEY` (Gemini 3.8 Flash) |
| AI Judge | `ANTHROPIC_API_KEY` (Claude Haiku 5.5) | `GROQ_API_KEY` (gpt-oss-120b) |

The Coach and the Judge must come from different model families (NFR3). **Admin → System status**
shows the active models and has a *Test connection* button.

## Email

`EMAIL_BACKEND=console` (default) sends nothing: staff see invitation links on screen, and the
administrator finds verification and password-reset links under **System status → Email outbox**.
For real email set `EMAIL_BACKEND=smtp` (Gmail app password, Brevo, Outlook, AWS SES, Azure) or
`resend` in `.env`.

## Deploying to the web

| Where | How | Files |
|---|---|---|
| Any Ubuntu server: **AWS EC2 / Lightsail, Azure VM, Hostinger VPS** | `bash deploy/server-setup.sh`, `bash deploy/configure.sh`, then `docker compose --profile https up -d --build` (free automatic HTTPS) | `docker-compose.yml`, `deploy/` |
| **Render + Vercel + Neon** (free plans) | Render Blueprint for the API, Vercel for the web app, Neon for PostgreSQL | `render.yaml`, `frontend/vercel.json` |

Backups: `bash deploy/backup.sh`. Updates: `bash deploy/update.sh`. The step-by-step guides
(with screenshots) are in the project documentation folder that sits next to this repository.

## Tests

```bash
cd backend  && uv run ruff check app tests && uv run pytest     # 600+ tests, real PostgreSQL
cd frontend && npm run typecheck && npm run build
cd e2e      && npm install && npx playwright test                 # the whole journey in a browser
```

The end-to-end test (`e2e/`) runs the TST101 test campaign against a running site: admin,
lecturer, two teams, an investor, the Coach, investing, the Judge, review, publication,
privacy, audit and password reset. Set `PF_BASE_URL`, `PF_ADMIN_EMAIL` and `PF_ADMIN_PASSWORD`
to point it at another server.

## Repository layout

```
backend/    FastAPI app (app/), Alembic migrations (security rules in migrations/security_sql.py), tests/
frontend/   Angular app (src/app/pages routes, src/app/ui design system, src/app/core API client)
e2e/        Playwright end-to-end test of the whole journey, with the test campaign's files
deploy/     server scripts (setup, configure, backup, update) and the HTTPS Caddyfile
scripts/    local development helpers (Windows PowerShell and bash)
docker-compose.yml · render.yaml · .github/workflows/ci.yml · .env.example
```
