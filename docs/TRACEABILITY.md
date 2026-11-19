# Requirements traceability

Every functional (FR) and non-functional (NFR) requirement from the Investigation Report
(Section 3.5) mapped to where it is implemented and how it is verified. Paths are relative to
`backend/` unless they start with `frontend/`. "DB" means the rule is enforced by PostgreSQL
itself (migrations/security_sql.py), so it holds even if application code is wrong.

## Functional requirements

| ID | Requirement (short) | Implementation | Verified by |
|---|---|---|---|
| FR1 | Only admins create/deactivate lecturer accounts | `services/admin.py`, `routes/admin.py`; accounts created by invite only (`services/accounts.py`) | `tests/test_admin.py` |
| FR2 | Lecturer creates a campaign, uploads brief + rubric, sets open/close times | `services/campaigns.py`, `services/rubric.py`, `rag/ingest.py`; wizard `frontend/src/app/(app)/lecturer/campaigns/new` | `test_campaigns.py`, `test_rubric_api.py` |
| FR3 | Per-investor cap; rubric and funding weights | `campaigns.investment_cap`, `rubric_weight`, `funding_weight` (DB CHECK: weights sum to 1) | `test_campaigns.py` |
| FR4 | Rubric parsed into addressable criteria | `rag/rubric_parser.py` (heuristic + LLM with verbatim anchors), lecturer review, `confirm_rubric` | `test_rag_rubric.py`, `test_rubric_api.py` |
| FR5 | Teams formed with verified university emails; one team per campaign | `services/teams.py`, `accounts.require_student_email`, join codes (`lookup_join_code`); DB partial unique index | `test_teams.py`, `test_auth.py` |
| FR6 | Private project room | RLS layer 3 (`pf_team_private` on coach tables), `access.require_team_member` | `test_db_integrity.py::test_coaching_is_private_to_the_team` |
| FR7 | Upload proposal, slides, video; replace while open | `services/submissions.py`; DB trigger `pf_submission_guard` (only open/funding) | `test_submissions.py`, `test_db_integrity.py` |
| FR8 | Every version kept; exactly one current | `submissions.version_no` + partial unique index on `is_current`; ready text immutable (DB) | `test_submissions.py`, `test_db_integrity.py` |
| FR9 | Coach reports unaddressed criteria quoting the rubric | `services/coach.py`, `ai/prompts.py`, `ai/coach_filter.py` (rubric quote must be verbatim) | `test_coach.py`, `test_coach_filter.py` |
| FR10 | Coach explains brief requirements on request | Coach "ask" mode, retrieval over the brief (`rag/retrieval.py`) | `test_coach.py` |
| FR11 | Coach refuses to write content, supply figures, predict grades, compare teams | 3 layers: prompt, strict schema (`ai/schemas.py`), output filter (`ai/coach_filter.py`) | `test_coach_filter.py` (>50 cases), `test_coach.py` |
| FR12 | Unlimited coaching subject to rate limiting | `campaigns.coach_hourly_limit`, counted from `coach_sessions` | `test_coach.py` |
| FR13 | Wallet per participant per campaign | `wallets` (unique campaign+user) | `test_ledger_api.py` |
| FR14 | Invest in other teams up to the cap | `services/ledger.py`; DB trigger `pf_ledger_validate` (cap, balance, no self-investment) | `test_ledger_api.py`, `test_db_integrity.py` |
| FR15 | Minimum distinct allocations | `min_distinct_allocations`, `funding.WalletState.complete`, `funding_signal(exclude_incomplete)` | `test_ledger_api.py`, `test_scoring.py` |
| FR16 | One-screen summary card with full proposal behind it | `teams.summary/highlights`, `GET /teams/{id}/proposal` | `test_pitches.py` |
| FR17 | Funding visibility: live / lecturer-only / revealed at close (+ hidden until threshold) | DB function `campaign_team_totals` applies the setting | `test_pitches.py`, `test_db_integrity.py` |
| FR18 | Who funded whom is lecturer-only by default | RLS: participants read only their own ledger rows; DB function `team_backers` | `test_db_integrity.py::test_participants_only_see_aggregates...` |
| FR19 | Anonymised team display | `services/visibility.team_display_name` | `test_pitches.py` |
| FR20 | External investors opt-in; team low-visibility mode | `external_investors_enabled`, `teams.low_visibility`, `visibility.team_listed_for` | `test_investors.py`, `test_pitches.py` |
| FR21 | No ranked leaderboard during a campaign | `visibility.allowed_sorts` (default shuffled order) | `test_pitches.py` |
| FR22 | Judge scores every criterion of every current submission after close | `services/judge.py` (job `judge_run`), only when locked/review | `test_judge.py` |
| FR23 | Every score carries a verbatim rubric quote and proposal quote with offsets | `judge_scores` columns; `ai/judge_gate.py` | `test_judge_gate.py`, `test_judge.py` |
| FR24 | Unmatched quotes rejected and regenerated | Gate + up to 3 attempts + escalation; DB trigger `pf_judge_score_gate` re-verifies | `test_judge.py`, `test_db_integrity.py::test_gate_*` |
| FR25 | Composite score, default 0.90/0.10 | `services/scoring.py` (min-max normalisation) | `test_scoring.py` |
| FR26 | Separate Prize mode | `scoring_mode = separate_prize` | `test_scoring.py` |
| FR27 | Reciprocal investment report before awards | `services/integrity.py`; publish requires acknowledgement | `test_integrity.py`, `test_awards_api.py` |
| FR28 | Coach explains its boundary when refusing | `coach_filter.refusal_explanation` | `test_coach.py`, `test_coach_filter.py` |
| FR29 | Ranked list proposed, published only after lecturer confirmation | `services/awards.py`; DB CHECK `published_at requires confirmed_by`; RLS hides unpublished awards | `test_awards_api.py`, `test_db_integrity.py` |
| FR30 | Lecturer views quotes and overrides with a reason | `POST /judge-scores/{id}/override`, append-only `score_overrides` | `test_awards_api.py` |
| FR31 | Immutable audit entry for every score, override, investment, publication | `core/audit.py` → `audit_append()` (hash-chained, append-only) | `test_db_integrity.py::test_audit_chain_detects_tampering`, `test_audit_api.py` |
| FR32 | Settings changes audited | `services/campaigns.py` (reason required after draft) | `test_campaigns.py` |
| FR33 | Data handling notice | `campaigns.data_notice`, `notice_acknowledgements`, `/me/notices` | `test_me.py` |
| FR34 | Archive and start a new cohort | lifecycle → archived (DB: read-only), `POST /campaigns/{id}/clone` | `test_lifecycle.py`, `test_campaigns.py` |

## Non-functional requirements

| ID | Requirement (short) | Implementation | Verified by |
|---|---|---|---|
| NFR1 | Lecturer data isolated at the database layer | RLS on 20 tables + `SET LOCAL ROLE pitchfund_app` per transaction (`db/session.py`) | `test_db_integrity.py` (query without WHERE returns only own rows) |
| NFR2 | Atomic ledger, never negative, also under concurrency | Wallet row lock + derived balance in `pf_ledger_validate`; append-only | `test_db_integrity.py::test_concurrent_investments_never_overdraw` (20 parallel → exactly 10 succeed) |
| NFR3 | Coach and Judge use different models/families and prompts | `ai/base.py` family check blocks the Judge; separate prompts; no shared state | `test_ai_providers.py` |
| NFR4 | Repeat-scoring variance measured and reported | Evaluation lab consistency study (`services/evaluation.py`, `evaluation/stats.py`) | `test_evaluation.py`, `test_stats.py` |
| NFR5 | Submission order randomised per run | Seeded shuffle stored in `judge_runs.submission_order`; per-task independent calls | `test_judge.py` |
| NFR6 | Outcomes auditable by language background and residency | Consented self-declaration; DB function `fairness_team_groups` (k-anonymous) | `test_evaluation.py` |
| NFR7 | Student text sanitised against prompt injection | `rag/extract.py` (hidden text), `rag/sanitize.py` (instruction-like spans), delimited data blocks | `test_rag_extract.py`, `test_rag_sanitize.py`, `test_seed.py` |
| NFR8 | Campaign setup under one hour | Wizard defaults, rubric parsing, clone previous campaign | UAT |
| NFR9 | Usable on mobile | Responsive layouts (sidebar drawer, single-column at < 1024 px) | Manual + UAT |
| NFR10 | Coach responds fast enough for drafting | Small fast model, latency recorded in `coach_sessions.latency_ms` | `test_coach.py` |
| NFR11 | PDPA; student work never used for training | Local embeddings, data notice, retention setting, provider warnings (Gemini free tier) | Documented in the guide |
| NFR12 | Every score/override/publication attributable | `actor_user_id` + timestamp in audit and override rows | `test_audit_api.py` |
| NFR13 | Model, prompt and retrieval parameters recorded per run | `judge_runs` (provider, model, family, prompt_version, temperature requested/applied, effort, embedding model, retrieval params, seed) | `test_judge.py` |
| NFR14 | Degrade safely when the model endpoint is unavailable | Postgres job queue; `ProviderUnavailable` → `waiting_for_model`, automatic retry with back-off | `test_judge.py` |
