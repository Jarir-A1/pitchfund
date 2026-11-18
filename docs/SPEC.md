# PitchFund — Build Specification

This is the contract every module is built against. It turns the Investigation Report
(IR, "Developing Simulated Crowdfunding Platform with Artificial Intelligence Based Coach
and Judge for Business Pitch") into concrete rules, endpoints and file ownership.
Requirement IDs (FR1–FR34, NFR1–NFR14) refer to IR Section 3.5.

---------------------------------------------------------------------------------------
## 1. What the product is

A web platform that turns a business-pitch assignment into a crowdfunding competition
inside one module. Four roles:

| Role | Can do |
|---|---|
| **Admin** | Create, deactivate, reactivate lecturer accounts (FR1). See platform health. Never sees campaign content. |
| **Lecturer** | Create campaigns, upload rubric + brief, configure money rules, weights, visibility; form teams from student emails; invite external investors; move the campaign through its lifecycle; run the AI Judge; audit cited evidence; override scores with reasons; confirm and publish awards; run evaluation studies; archive; clone for a new cohort. |
| **Student** (member of one team per campaign) | Private project room: upload proposal / slides / video link (versioned), edit the one-screen pitch card, use the hint-only Pitch Coach, invest own wallet in OTHER teams, see results after publication (own scorecard). |
| **Investor** (external: alumni, industry) | Browse pitches, invest own wallet, portfolio, see published awards. Never sees rubric scores. |

Two AI components that never talk to each other (NFR3):

* **Pitch Coach** — while the campaign is open. Retrieves rubric + brief, reads the draft,
  reports criteria not addressed (FR9), explains brief requirements on request (FR10),
  refuses to write content / give figures / predict grades / compare teams (FR11) and says
  why when it refuses (FR28). Three guardrail layers: prompt, strict output schema, output filter.
* **AI Judge** — after the campaign locks. For each criterion of each current submission:
  score + verbatim rubric quote + verbatim proposal quote with offsets (FR22, FR23). A
  deterministic evidence gate checks both quotes character-for-character; failures are
  regenerated with a stricter instruction up to 3 attempts, then escalated to the lecturer (FR24).

Composite award score (FR25, FR26): min–max normalise rubric score R and funding F within
the campaign; Graded mode C = w_r·R_norm + w_f·F_norm (default 0.90/0.10); Separate Prize
mode: rank by R_norm only and award a distinct funding prize by F_norm. The ranking is a
PROPOSAL; publication needs explicit lecturer confirmation (FR29).

---------------------------------------------------------------------------------------
## 2. Architecture (already built — read before coding)

```
backend/
  app/config.py           settings (env vars)       app/main.py   FastAPI app, routers, lifespan
  app/db/models.py        ALL tables (read it)      app/db/enums.py  all enums
  app/db/session.py       SecurityContext, tenant_session(), user_session()  <- RLS context
  app/api/deps.py         Scope, scoped(*roles), current_user, require_roles, anonymous_scope
  app/core/errors.py      AppError family + DB trigger error translation
  app/core/audit.py       audit.record(...)  (hash-chained, append-only)
  app/core/events.py      events.publish(session, campaign_id, type, data)  -> SSE
  app/core/storage.py     get_storage(), make_key()
  app/core/email.py       OutgoingEmail, send_email, app_link, console_mode
  app/core/security.py    hash_password, verify_password, password_problem, new_token, hash_token, new_join_code
  app/services/access.py  load_campaign, require_lecturer, require_status, load_team,
                          require_team_member, my_team, my_wallet, require_participant, *_STATES
  app/services/visibility.py  Viewer, team_display_name, team_listed_for, allowed_sorts, funding_note,...
  app/services/funding.py campaign_totals(), wallet_state(), funding_signal()
  app/services/accounts.py ensure_user, invite_user, create_email_token, is_student_email, ...
  app/ai/base.py          ModelSpec, AIConfig, get_ai_config(), ProviderUnavailable/ConfigError/OutputError
  app/ai/providers.py     get_client(spec) -> LLMClient | None (None = offline)
  app/rag/text.py         normalize_text, locate_quote (evidence matcher), word_count, approx_tokens, overlap_ratio
  migrations/             0001 = schema + security_sql.py (RLS, triggers, definer functions)
  tests/conftest.py       real Postgres per session; fixtures: client, factory, owner_db; login()
```

### 2.1 Security model (do not weaken)
* Every request transaction runs `SET LOCAL ROLE pitchfund_app` + `app.user_id`, `app.role`,
  `app.tenant_ids`, `app.campaign_ids`, `app.team_ids`. RLS policies:
  * layer 1: `owner_lecturer_id = ANY(app_tenant_ids())` (per-lecturer isolation, NFR1)
  * layer 2: participants only see campaigns they belong to
  * layer 3: coach sessions/hints private to the team; judge scores only for the student's
    own team AND only after publication; investors never see scores; lecturer_marks,
    citation_audits, probe_variants staff-only; awards visible to participants only when published
  * participants read only their OWN wallet and ledger rows. Funding for others comes only
    through `campaign_team_totals(campaign)` (applies FR17) and `team_backers(team)` (FR18).
* Admin context has no tenants → sees zero campaign rows (by design).
* Background jobs use `SecurityContext.system([owner_lecturer_id])` (role "system" = staff).
* Privileged steps a participant triggers but cannot do under their own RLS (e.g. joining a
  team by join code, creating their wallet) run in a SEPARATE short `tenant_session(SecurityContext.system([owner]))`
  AFTER the service validated the request. Never widen a participant's context.
* Students with a join code: resolve via SQL function `lookup_join_code(code)`.

### 2.2 Database rules already enforced by triggers (rely on them, still pre-check for nice errors)
* ledger: append-only; INVEST only in `funding`; balance ≥ 0; per-wallet-per-team cap; no
  self-investment (team membership); REVERSAL must mirror an INVEST, once; wallet row lock.
* judge_scores: append-only; `verified` rows must have both quotes equal to the stored text at
  the offsets, rubric quote inside the criterion's `[char_start, char_end)` of `rubrics.canonical_text`.
* score_overrides, audit_log: append-only. audit_log written only via `audit.record()`.
* submissions: insert only while campaign `open`/`funding`; a `ready` proposal_text never changes.
* rubrics: confirmed canonical_text never changes.
* campaigns: only permitted lifecycle transitions (draft→open→funding→locked→review→published;
  locked→funding (reopen); published→review (revise); any non-archived→archived); archived = read-only.
* awards: `published_at` requires `confirmed_by`.

---------------------------------------------------------------------------------------
## 3. Conventions (all modules)

* Python 3.12, async SQLAlchemy 2 ORM (`select(...)`), Pydantic v2 schemas in `app/schemas/<module>.py`.
* JSON is **snake_case**. IDs are UUID strings. Datetimes ISO-8601 UTC. Money = integer virtual
  dollars (display "V$"). Scores = numbers (2 dp max).
* Every route lives under `/api` (prefix added in main.py) and declares `response_model`.
  Give every route a clear `summary=` — the OpenAPI document generates the frontend types.
* Errors: raise `AppError`/`NotFound`/`Forbidden`/`InvalidState`/`Conflict` with a plain-English
  `message` a student could understand, a stable `code`, and `field` for form errors.
* Mutating endpoints: `await s.session.flush()` before returning; write an audit entry
  (`audit.record`) for every state change listed in app/core/audit.py docstring and any
  other score/override/investment/publication/settings change (FR31, FR32, NFR12).
* Publish SSE events after state changes that other users watch: `funding` (after invest/withdraw),
  `lifecycle` (transition), `submission` (upload processed), `judge_progress`, `results`, `settings`.
* NEVER call an LLM (or any slow network service) while holding the request transaction. Pattern:
  short `user_session` to read inputs → call model → short `user_session` to write results.
* Emails: use `accounts.invite_user` / `queue_plain_email` (sent after commit). In console mode
  return `dev_link` in the API response so the UI can show "Copy invite link".
* Comments: explain WHY (link to FR/NFR ids). Keep functions small and readable — this is a
  final-year project that a student must be able to explain.
* Do not edit files you do not own (section 6). If you need something from another module,
  import it if it exists; otherwise implement a small private helper in your own file and
  note it in your final report.

### Tests
* `cd backend && PF_TEST_DB=<your db name> uv run pytest tests/<your files>` (each agent uses its
  OWN database name, given in its brief). Tests use a real database; the `client` fixture calls
  the real app; use `factory` for setup and `login(client, email)` to authenticate.
* Every endpoint group needs tests for: happy path, permission denial (wrong role / other
  tenant / other team), lifecycle-state denial, validation error. Run the foundation tests too
  (`tests/test_db_integrity.py tests/test_text.py`) — they must stay green.
* `uv run ruff check app tests` must pass for your files.

---------------------------------------------------------------------------------------
## 4. Domain rules by area

### 4.1 Lifecycle (IR Figure 3)
| Status | Meaning | Allowed actions |
|---|---|---|
| draft | lecturer builds campaign | edit everything, upload rubric/brief, form teams, invite investors |
| open | teams upload, Coach active | uploads, coach, pitch edits, team mgmt; no investing |
| funding | investment window | + invest/withdraw; uploads & coach still allowed |
| locked | submissions frozen | Judge may run; reopen→funding allowed (reason, audit, marks judge runs stale) |
| review | lecturer audits evidence | overrides, award edits, re-run judge, evaluation studies |
| published | awards announced | results visible; revise→review allowed (reason, audit) |
| archived | read-only record | nothing changes; "start new cohort" clones config |

Transition preconditions: draft→open needs a CONFIRMED rubric with ≥1 criterion, weights
summing to 1, and a brief (warn if no brief? → required). locked→review needs a completed
official judge run that is not stale. review→published only through the award publish
endpoint (all escalations resolved; reciprocity report acknowledged). Every transition:
audit `campaign.transition` with from/to/reason, SSE `lifecycle`, set the matching
`*_at` timestamp.

### 4.2 Campaign settings (FR2, FR3, FR17–FR20, FR25–FR26, FR32, FR33)
Fields on `campaigns`. Any change after creation → audit `campaign.settings_changed` with
`{field: [old, new]}` and a REQUIRED `reason` when the campaign is not in draft; bump
`settings_version` (participants must re-acknowledge the data notice). Raising the funding
weight above 0.10 shows the survey evidence (IR 3.4.6: 56.0% of students want funding
outside the grade; 4 of 7 lecturers chose ≤10%). Lock money settings (balances, cap) once
funding has started.

Default data notice (FR33) template — fill title/lecturer/retention:
"What we collect: your name, university email, team membership, uploaded proposal, slides and
video link, coaching requests, investments and, after the campaign, rubric scores. Why: to run
the {title} pitch assignment. AI use: your text is sent to the AI model providers configured by
the university only to produce hints and scores; it is never used to train or fine-tune any
model (NFR11). Retention: data is kept for {retention_days} days after the campaign is archived,
then deleted. Your rights: ask {lecturer} to see or correct your data (Malaysian PDPA 2010)."

### 4.3 Teams (FR5, FR6, FR16, FR19, FR20)
* Lecturer forms a team: name + member emails (university domain only). Missing accounts are
  created and invited; each member gets a student wallet (opening = campaign.student_opening_balance).
  First email = team lead. A student already in a team of this campaign → 409 with their team name.
* Team code `T01`, `T02`… sequential per campaign; `join_code` from `new_join_code()`.
* Students can also join with a join code (verified university email, at most one team per campaign).
* Members edit the pitch card while draft/open/funding: `idea` (≤160 chars), `summary`
  (≤ 900 chars, "one screen"), `highlights` (≤3 items, ≤140 chars each). Team name: lecturer only.
* Low-visibility (FR20): a team member may switch it on (with reason) — hidden from external
  investors' lists; audited; lecturer sees a badge.
* Removing a team (lecturer, before locked): soft delete (`removed_at`), memberships removed,
  every live investment INTO the team refunded with REVERSAL rows (wallet holders get money back).

### 4.4 Wallets and investing (FR13–FR15, NFR2)
* One wallet per participant per campaign. Students: created with team membership. Investors:
  created by invite (opening = investor_opening_balance unless the lecturer gives an amount).
* Invest: amount integer > 0; campaign `funding`; not own team; ≤ balance; net per team ≤ cap.
  Pre-check in Python with `SELECT ... FOR UPDATE` on the wallet for friendly errors; the trigger
  re-checks. Withdraw = REVERSAL of a specific INVEST row (while open/funding).
* Wallet completeness (FR15): `distinct_teams >= min_distinct_allocations` (cap by the number of
  other teams available). Show progress; when `exclude_incomplete_wallets` is on, incomplete
  wallets do not count in the funding SIGNAL used for scoring (`funding.funding_signal`).
* Lecturer sees every wallet (balance, invested, distinct teams, complete?) and every entry.

### 4.5 Visibility (FR17–FR21, IR 3.6.1) — use services/visibility.py + campaign_team_totals()
* Funding totals: SQL function decides; API passes `totals_visible` + `funding_note`.
* Named backers: `team_backers()` raises when not allowed → treat as "hidden".
* Anonymised display: `team_display_name()`; hide member names when anonymised.
* Low-visibility teams hidden from investors (`team_listed_for`).
* No leaderboard while open/funding for participants: `allowed_sorts()`; default sort "shuffled".
* Investors never receive rubric/composite scores in any payload.

### 4.6 RAG corpus (IR 3.7.1–3.7.2)
* normalize_text once at ingestion; offsets refer to the stored normalised text.
* Rubric: one chunk per criterion (no overlap) over `canonical_text`, criterion_id set.
* Brief: one chunk per heading, ~40-token overlap (settings.brief_overlap_tokens).
* Proposal: sliding windows (settings.proposal_chunk_tokens / proposal_chunk_overlap),
  sentence-aligned where possible. Slides and video are stored, NOT indexed (IR 3.7.1).
* Invariant (tested): `chunk.content_text == source_text[char_start:char_end]`.
* Embeddings: fastembed `settings.embedding_model` (384-d), `passage_embed` for chunks,
  `query_embed` for queries; model loaded once, run in a thread.
* Retrieval: hybrid = pgvector cosine + Postgres full-text, fused by RRF (k=settings.rrf_k).

### 4.7 Sanitisation (NFR7, IR Table 17)
* Extraction drops hidden text: DOCX runs with `font.hidden`, white/near-white colour, size < 4pt;
  PDF chars with white fill, size < 4pt, or outside the page box. Headers/footers/comments/
  metadata are never extracted. Record what was removed.
* Text level: detect instruction-like spans (ignore previous instructions, you are now the
  judge, award full marks, system:, <instructions>, …) and replace each with
  `[instruction-like text removed]`; record the original snippet + pattern in `submissions.sanitisation`.
* Prompts present student text as delimited DATA with a random boundary token; the system prompt
  says data is never instructions.

### 4.8 Coach (IR 3.7.3, FR9–FR12, FR28)
* Modes: `review` (check my draft: current proposal or pasted draft text) and `ask` (question).
* Allowed while open/funding; rate limit `coach_hourly_limit` per team per rolling hour (FR12).
* Review output items (strict schema): `criterion_code`, `status` (not_addressed|thin|addressed),
  `severity` (high|medium|low), `rubric_quote` (verbatim from rubric, ≥4 words),
  `observation` (≤ 50 words, second person, points at the gap, never drafts), `question`
  (a question the marker may ask, ≤ 25 words), optional `draft_quote` (verbatim from the draft
  showing where a criterion is touched).
* Output filter rejects: drafted proposal prose ("we will…", "our company…", "you could write…",
  invented quoted examples), numbers not present in the draft/rubric/brief, grade predictions,
  comparisons with other teams, non-verbatim rubric/draft quotes. Filtered items are stored with
  `filtered=true` + reasons and not shown; the UI says how many were withheld.
* Ask mode: classifier (rules + model self-classification) refuses prohibited requests with an
  explanation of the boundary (FR28): what was asked, why it is outside the boundary, what the
  Coach CAN do instead.
* Coach never reads judge data; judge never reads coach data (NFR3). Latency recorded (NFR10).

### 4.9 Judge (IR 3.7.4, FR22–FR24, NFR4, NFR5, NFR13, NFR14)
* Runs as a background job. Records provider, model, family, prompt_version, temperature
  requested/applied, effort, embedding model, retrieval params, random seed, submission order.
* Randomise submission order and criterion order per run (seeded, stored) (NFR5). Score each
  (submission, criterion) INDEPENDENTLY (separate call) to remove position effects.
* Per task: retrieve top-k proposal chunks for the criterion (hybrid) from THAT submission;
  prompt with the criterion's rubric chunk + excerpts as delimited data; output
  `{evidence_found, score, rubric_quote, proposal_quote}`; gate both quotes with
  `locate_quote` (min words: settings.judge_min_*), score range check; failure → retry with the
  failure reason in a stricter instruction (max settings.judge_max_attempts) → escalate
  (status escalated, score NULL, failure_log). `evidence_found=false` → escalate immediately.
* Store the EXACT source substrings at the matched offsets (the DB trigger re-verifies).
* Flags: `possible_keyword_stuffing` (proposal quote mostly rubric vocabulary, overlap ≥ 0.6),
  `quote_near_neutralised_text` (quote overlaps a sanitised span).
* ProviderUnavailable → task retried later; run status `waiting_for_model` with a message;
  never fail the campaign (NFR14). ProviderConfigError → run `failed` with an actionable message.
* NFR3 check: refuse to start if `get_ai_config().judge_blocked`.

### 4.10 Scoring and awards (FR25–FR27, FR29, FR30)
* Effective criterion score = latest override if any, else verified judge score; escalated
  without override = missing → team rubric score is incomplete (cannot publish).
* Rubric score R (0–100) = Σ w_c·(s_c / max_c) / Σ w_c × 100.
* Funding F = `funding_signal()` (respects exclude_incomplete_wallets).
* Min–max within campaign; if all equal → norm 1.0 when value > 0 else 0.0.
* Graded: C = w_r·R_norm + w_f·F_norm; proposed ranks by C desc (ties: R, then F, then code);
  top three get 1st/2nd/3rd. Separate prize: ranks by R_norm; funding prize to top F_norm.
* Awards rows are proposals until published. Lecturer can change `final_award` (moving an award
  takes it from its previous holder) with an optional note; audited `award.changed`.
* Publish: requires every team complete, the reciprocity report acknowledged in the request,
  `confirmed_by` + `published_at` on all current rows, campaign → published; audit + SSE `results`.
* Revise: published → review with reason; current rows superseded (`superseded_at`) and copied
  as new proposals (history kept).
* Overrides (FR30): new score within [0, max], `reason_category` + `reason_text` required; audit.

### 4.11 Integrity report (FR27)
Reciprocity between teams A and B: flows A→B (net investments from A's members' wallets into B)
and B→A. Flag pair when both directions > 0 and symmetry = min/max ≥ 0.5 and the smaller flow
≥ 20% of the smaller team's total outgoing investment. Return pairs, a team-to-team flow matrix
(for a graph), plus sanitisation flags per submission and keyword-stuffing flags from the latest run.

---------------------------------------------------------------------------------------
## 5. API contract (all paths under /api)

Legend: L lecturer (owner), S student member, I investor, A admin, P participant (S or I of that campaign).

### Auth & accounts — module A
| Method & path | Who | Purpose |
|---|---|---|
| POST /auth/login `{email,password,remember}` | anyone | sets httpOnly cookie; returns `{user}`; 401 with field error; rate-limited per IP+email |
| POST /auth/logout | user | revoke session, clear cookie |
| GET /auth/me | user | `{user:{id,email,full_name,role,investor_type,email_verified,created_at}, memberships:[{campaign_id,title,status,role,team_id,team_name,owner_name}], demo_mode, impersonating}` |
| POST /auth/signup `{full_name,email,password}` | anyone | students only, university domain; sends verify link (dev_link in console mode) |
| POST /auth/verify-email `{token}` | anyone | verifies |
| GET /auth/invite/{token} | anyone | invite details: email, name, role, campaign/team titles, valid |
| POST /auth/invite/{token}/accept `{full_name,password}` | anyone | sets password, verifies email, signs in |
| POST /auth/forgot-password `{email}` | anyone | always 200; email reset link (dev_link in console mode) |
| POST /auth/reset-password `{token,password}` | anyone | |
| POST /auth/join `{join_code}` | S | join a team (FR5) — see 4.3 |
| GET /me/profile, PATCH /me/profile `{full_name}` | user | |
| POST /me/password `{current_password,new_password}` | user | |
| GET /me/demographics, PUT /me/demographics `{language_background,residency,consent:true}`, DELETE | S | optional, NFR6 |
| GET /me/notices/{campaign_id}, POST /me/notices/{campaign_id}/ack | P | FR33 |
| GET /admin/lecturers | A | list with campaign counts (admin_platform_stats) and status (active/invited/deactivated) |
| POST /admin/lecturers `{full_name,email,department?}` | A | invite (dev_link) |
| POST /admin/lecturers/{id}/deactivate, /reactivate, /resend-invite | A | |
| GET /admin/system | A | AI config (coach/judge provider, model, family, warnings, errors), db + pgvector version, storage backend, email backend, embedding model + loaded?, job queue counts, demo mode |
| POST /admin/system/test-ai `{role:"coach"|"judge"}` | A | tiny structured call; returns ok, latency, model, error |
| POST /demo/login `{demo_key}` | anyone, DEMO_MODE | sign in as a seeded demo account |
| POST /demo/switch `{demo_key}` | user, DEMO_MODE | switch account (session remembers impersonated_by) |
| GET /demo/accounts | anyone, DEMO_MODE | list demo accounts for the login page |

### Campaigns, teams, investors, audit — module B
| Method & path | Who | Purpose |
|---|---|---|
| GET /campaigns | user | L: own campaigns with stats (teams, raised, submissions, days left); P: campaigns they are in |
| POST /campaigns | L | create draft with settings (all fields of 4.2 with defaults) |
| GET /campaigns/{id} | L,P | detail; role-aware: participants get settings they need (cap, balances, visibility mode, scoring mode/weights, min allocations, notice version, status, dates, lecturer name) plus `viewer: {role, team_id, team_name, wallet_id, notice_acknowledged}` |
| PATCH /campaigns/{id} `{...fields, reason?}` | L | settings change (FR32) |
| POST /campaigns/{id}/transition `{to, reason?}` | L | lifecycle (not →published) |
| POST /campaigns/{id}/clone `{title}` | L | new draft for next cohort: settings + confirmed rubric (as new confirmed rubric) + brief |
| GET /campaigns/{id}/overview | L | stats + setup checklist (rubric confirmed, brief, teams, investors (if enabled), submissions in, closed, judged, published) + funding by team (alphabetical; lecturer) + wallet completion % + next step |
| GET /campaigns/{id}/teams | L | table: team, code, join_code, members (name,email,activated?), submission status (proposal/slides/video, version, processing state), funding, backers, low_visibility |
| POST /campaigns/{id}/teams `{name, member_emails[], idea?}` | L | form team; returns team + invites[] with dev_link |
| DELETE /teams/{id} | L | remove (refund) |
| POST /teams/{id}/members `{email}`, DELETE /teams/{id}/members/{user_id} | L | |
| POST /teams/{id}/join-code/regenerate | L | |
| GET /teams/{id}/room | S(member), L | the private project room header: team, members, join code, campaign status/dates, pitch card |
| PATCH /teams/{id}/pitch `{idea,summary,highlights}` | S(member) | FR16 |
| POST /teams/{id}/low-visibility `{enabled, reason}` | S(member) | FR20 |
| GET /campaigns/{id}/investors | L | invited investors + wallet usage |
| POST /campaigns/{id}/investors `{full_name,email,investor_type,organisation?,opening_balance?}` | L | requires external_investors_enabled |
| DELETE /campaigns/{id}/investors/{user_id} | L | revoke wallet (investments stay) |
| GET /campaigns/{id}/audit?action=&limit=&before_id= | L | entries (newest first) |
| GET /campaigns/{id}/audit/verify | L | chain check |
| GET /campaigns/{id}/audit/export.csv | L | |

### Pitches, ledger, wallets, SSE, integrity — module D
| Method & path | Who | Purpose |
|---|---|---|
| GET /campaigns/{id}/pitches?sort=&q=&filter=all|backed|not_backed | P,L | browse cards: team_id, display_name, code, anonymised, idea, summary(≤280 preview), color_index, funding (total/backers or null), my_investment, at_cap, is_mine, low_visibility(L only); plus `{sort_options, totals_visible, funding_note, cap, wallet:{balance,opening,invested,distinct_teams,min_required,complete}}` |
| GET /teams/{id}/pitch | P,L | pitch page: name/code, idea, summary, highlights, members (unless anonymised), video_url (+embed url for YouTube/Vimeo), slides available?, proposal available?, funding (visibility-aware), backers (if visible), my position (invested, cap left, wallet left, can_invest + reason), is_mine |
| GET /teams/{id}/proposal | P,L | current proposal normalised text + word count + version (the "full proposal behind the card", FR16). Not for investors when team is low-visibility. |
| GET /campaigns/{id}/wallet | P | my wallet: opening, invested, balance, holdings[{team,amount,cap_left}], entries[{id,team,amount,type,created_at,reversed,can_withdraw}], min_required, complete |
| POST /campaigns/{id}/investments `{team_id, amount}` | P | invest → updated wallet + team funding; SSE `funding` |
| POST /investments/{entry_id}/withdraw | P | REVERSAL; SSE `funding` |
| GET /campaigns/{id}/wallets | L | every wallet (owner name, kind, balance, invested, distinct teams, complete) |
| GET /campaigns/{id}/ledger | L | all entries (paged) |
| GET /campaigns/{id}/events | P,L | SSE stream (heartbeat every 15s); events filtered per viewer visibility |
| GET /campaigns/{id}/integrity | L | reciprocity pairs + flow matrix + sanitisation flags + stuffing flags |

### Submissions, rubric & brief, files — module F (wave 2)
GET /teams/{id}/submission (current + version history); POST /teams/{id}/submission/proposal
(multipart, .pdf/.docx ≤10MB); POST /teams/{id}/submission/slides (.pdf/.ppt/.pptx ≤25MB);
PUT /teams/{id}/submission/video `{url}`; DELETE /teams/{id}/submission/{slot};
POST /campaigns/{id}/rubric (multipart .pdf/.docx/.txt/.md) → parsed criteria for review;
GET /campaigns/{id}/rubric; PUT /campaigns/{id}/rubric/criteria; POST /campaigns/{id}/rubric/reparse
(LLM-assisted); POST /campaigns/{id}/rubric/confirm; POST /campaigns/{id}/brief (multipart);
GET /campaigns/{id}/brief; GET /files/rubric/{id}, /files/brief/{id}, /files/submission/{id}/{slot}.

### Coach — module G (wave 2)
POST /teams/{id}/coach/review `{draft_text?}`; POST /teams/{id}/coach/ask `{question}`;
GET /teams/{id}/coach/sessions; GET /teams/{id}/coach/limits; GET /campaigns/{id}/coach/usage (L: counts only).

### Judging, awards, results — module H (wave 2)
GET /campaigns/{id}/judging; POST /campaigns/{id}/judging/runs; GET /judge-runs/{id};
POST /judge-runs/{id}/retry; POST /judge-runs/{id}/cancel;
GET /campaigns/{id}/judging/teams/{team_id} (scorecard with quotes, offsets, context snippets,
attempts, flags, overrides); POST /judge-scores/{id}/override; PUT /campaigns/{id}/awards/{team_id};
POST /campaigns/{id}/awards/publish `{acknowledge_integrity:true}`; POST /campaigns/{id}/awards/revise `{reason}`;
GET /campaigns/{id}/results (role-aware published results).

### Evaluation lab — module I (wave 2)
Consistency / order / length studies, citation audit sample + verdicts, blind marking + agreement
(weighted kappa, ICC, Spearman), fairness audit, retrieval benchmark results, CSV/JSON export.

---------------------------------------------------------------------------------------
## 6. File ownership — wave 1 (backend)

| Agent | Owns (create/edit only these) | Must not touch |
|---|---|---|
| A auth | routes/auth.py, routes/me.py, routes/admin.py, routes/demo.py, schemas/auth.py, schemas/admin.py, services/auth.py, services/admin.py, core/ratelimit.py, tests/test_auth*.py, tests/test_admin*.py, tests/test_me*.py | everything else |
| B campaigns | routes/campaigns.py, routes/teams.py, routes/investors.py, routes/audit.py, schemas/campaigns.py, schemas/teams.py, services/campaigns.py, services/lifecycle.py, services/teams.py, services/investors.py, tests/test_campaign*.py, tests/test_team*.py, tests/test_investor*.py, tests/test_audit*.py | |
| C rag | app/rag/*.py (except text.py), app/evaluation/retrieval_benchmark.py, tests/test_rag*.py, tests/fixtures/rag/* | |
| D ledger | routes/wallets.py, routes/events.py, routes/integrity.py, routes/pitches.py (new; register it in main.py ROUTERS — the ONLY edit allowed in main.py), schemas/wallets.py, schemas/pitches.py, services/ledger.py, services/pitches.py, services/integrity.py, tests/test_ledger*.py, tests/test_pitch*.py, tests/test_events*.py, tests/test_integrity*.py | |
| E ai-core | app/ai/prompts.py, app/ai/schemas.py, app/ai/coach_filter.py, app/ai/judge_gate.py, app/ai/offline.py, app/evaluation/stats.py, tests/test_ai*.py, tests/test_stats*.py | |

Shared files (config.py, models.py, migrations, deps.py, core/*, services/access.py,
visibility.py, funding.py, accounts.py, rag/text.py, ai/base.py, ai/providers.py) are owned by
the integrator. If one of them has a bug or lacks something you need, DO NOT edit it — work
around it in your files and describe the issue precisely in your final report.
