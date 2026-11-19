# PitchFund

**Simulated crowdfunding platform with an AI-based Coach and Judge for business pitches.**
Final Year Project, BSc (Hons) Computer Science (Artificial Intelligence), Asia Pacific University.

Student teams pitch their business ideas to classmates and invited alumni, who back them with
virtual dollars. While the campaign is open, a **hint-only Pitch Coach** tells each team which rubric
criteria its draft does not yet address, and never writes the work for them. After the campaign
locks, an **evidence-cited AI Judge** scores every criterion. Each score comes with two verbatim
quotations, one from the rubric and one from the team's own proposal, and a deterministic gate checks
them character by character. The **lecturer confirms** the proposed awards before anything is
published.

```mermaid
flowchart LR
  subgraph Browser
    UI[Next.js 16 app<br/>React 19 · TypeScript · Tailwind]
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
  W -- Coach --> C[Small fast model<br/>GPT-5 Nano / Gemini Flash]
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

See [docs/TRACEABILITY.md](docs/TRACEABILITY.md) for all 34 FRs and 14 NFRs mapped to code and tests.

## Quick start

**With Docker (recommended):**
```bash
cp .env.example .env
docker compose up --build
```
Open http://localhost:3000. Demo data is created on first start.

**Without Docker:** see the setup guide (`docs/PitchFund_Setup_and_Deployment_Guide.docx`) or run
`scripts/dev-db-windows.ps1`, `scripts/dev-backend.ps1` and `scripts/dev-frontend.ps1`.

### Demo accounts (password `demo1234`)
| Role | Email |
|---|---|
| Admin | admin@apu.edu.my |
| Lecturer | aisha.rahman@apu.edu.my |
| Student (Bubble Tea Bros) | tp080392@mail.apu.edu.my |
| Investor (alumni) | tan.wk@alumni.apu.edu.my |

The sign-in page also offers one-click demo sign-in, and the **Guided tour** walks through every feature.

## AI providers

Without any key, the built-in **offline** Coach and Judge run (transparent heuristics, clearly
labelled). Add keys in `.env`:

| Preset | Coach | Judge | Keys |
|---|---|---|---|
| `paid` | OpenAI GPT-5 Nano (falls back to gpt-6-luna) | Claude Haiku 5.5 | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` |
| `free` | Google Gemini Flash (free tier) | gpt-oss-120b on Groq (free tier) | `GEMINI_API_KEY`, `GROQ_API_KEY` |

`AI_PRESET=auto` (default) picks per role from the keys present. **Admin → System status** shows the
active models and has a *Test connection* button.

## Tests

```bash
cd backend && uv run pytest        # 600+ tests against a real PostgreSQL (see tests/conftest.py)
cd frontend && npm run typecheck && npm run lint && npm run build
```

## Repository layout

```
backend/    FastAPI app (app/), Alembic migrations (security rules in migrations/security_sql.py), tests/
frontend/   Next.js app (src/app routes, src/components/ui design system, src/lib API client)
docs/       SPEC.md, FRONTEND_SPEC.md, TRACEABILITY.md, evaluation/, setup guide (.docx)
deploy/     Caddyfile (HTTPS)        scripts/  local development helpers
docker-compose.yml · render.yaml · .github/workflows/ci.yml
```
