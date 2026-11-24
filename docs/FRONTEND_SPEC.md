# PitchFund — Frontend Specification

Angular 22 (standalone components, signals, zoneless change detection, TypeScript, Tailwind CSS
v4) in `frontend/`. Server data goes through TanStack Query for Angular; dialogs, drawers and menus
use the Angular CDK. The browser talks only to the web app's own address: `/api/*` is forwarded to
FastAPI (`proxy.conf.json` in development, `Caddyfile` in Docker, `tools/vercel-output.mjs` on
Vercel).

## 1. Already built (use it, do not rewrite it)

| File | What it gives you |
|---|---|
| `src/styles.css` | Design tokens (light + dark). Utilities: `bg-surface`, `bg-surface-2/3`, `bg-sunken`, `border-line`, `text-fg`, `text-fg-muted`, `text-fg-subtle`, `bg-primary`, `text-link`, `bg-primary-soft`, and families `funding`, `award`, `ai`, `danger`, `warning`, `info`, `success` each with `-soft` and `-line`. Classes `.num` (tabular numbers), `.quote` (serif italic citation), `mark.evidence`, `.flash` (live update highlight), `.live-dot`, `.no-print`. |
| `src/app/ui/button.ts` | `button[pfButton]` / `a[pfButton]` (primary, secondary, ghost, danger, subtle, link; sm/md/lg; `loading`, `block`), `button[pfIconButton]` |
| `src/app/ui/badge.ts` | `pf-badge` (tones), `pf-status-badge` (campaign lifecycle colours + hints), `pf-award-badge`, `STATUS_META` |
| `src/app/ui/card.ts` | `pf-card`, `pf-card-header` (title, description; slots `[icon]`, `[actions]`), `pf-card-body`, `pf-card-footer`, `pf-icon-tile` |
| `src/app/ui/field.ts` | `pf-field` (label/hint/error), `pf-input-group`, `[pfInput]` on input/textarea/select, `pf-checkbox`, `pf-switch`, `pf-segmented`, `pf-kbd` |
| `src/app/ui/dialog.ts` | `pf-dialog` (`[(open)]`, `form` + `(submitted)`, `[footer]` slot), `pf-drawer`, `ConfirmService.ask({title, message, confirmLabel, tone:'danger', requireReason:{label}})` returns `{confirmed, reason}` |
| `src/app/ui/feedback.ts` | `pf-notice` (tones), `pf-empty-state`, `pf-spinner`, `pf-skeleton`, `pf-progress-lines` |
| `src/app/ui/data.ts` | `pf-stat`, `pf-stat-row`, `pf-meter`, `pf-cap-meter`, `dl[pfKv]`, table directives `[pfTableWrap]`, `table[pfTable]`, `th[pfTh]`, `td[pfTd]`, `tr[pfTr]` (numeric alignment) |
| `src/app/ui/identity.ts` | `pf-avatar`, `pf-team-mark` (identity colour tile; shows code when anonymised) |
| `src/app/ui/page.ts` | `pf-page-header` (slots `[eyebrow]`, `[description]`, `[actions]`; one `<h1>`), `pf-section-header`, `pf-split` (slots `[main]` + `[aside]`) |
| `src/app/ui/quote.ts` | `pf-quote` (tone rubric/proposal/brief/draft), `pf-highlighted-text` (text + [start,end) highlights + window) |
| `src/app/ui/menu.ts` | `pf-menu` + `button[pfMenuItem]` (CDK menu), `pf-tabs` |
| `src/app/shell/*` | App shell (sidebar per role, top bar, breadcrumbs, account menu, demo switch/reset, guided tour). Pages set breadcrumbs with `injectCrumbs(() => [{label, href}])` from `shell/shell-state.ts`. |
| `src/app/core/api.ts` | `Api` service: `get/post/put/patch/delete/upload`, `ApiError` (`code`, `field`, `message`), `errorMessage(err)` |
| `src/app/core/api-types.ts` | Generated OpenAPI types: `components["schemas"]["XyzOut"]`. Regenerate: `npm run gen:api` (backend must run on :8000). |
| `src/app/core/auth.ts` | `AuthService` (`me` query, `signOut`), `homeFor(me)`, `ROLE_LABEL` |
| `src/app/core/format.ts` | `money` (V$), `num`, `pct`, `date`, `dateTime`, `dateShort`, `relative`, `daysLeft`, `score` |
| `src/app/core/events.ts` | `injectCampaignEvents(campaignId, onEvent?)` live SSE → invalidates query keys `["pitches",cid]`, `["pitch"]`, `["wallet",cid]`, `["campaign",cid]`, `["room"]`, `["submission"]`, `["judging",cid]`, `["judge-run"]`, `["results",cid]`, `["me"]`. Use these query keys. |
| `src/app/core/queries/*` | Query and mutation helpers per area (`injectCampaign`, `injectJudging`, `injectWallet`, …). |
| `src/app/shell/app-shell.ts` | Auth guard + shell for every signed-in page. `src/app/pages/auth/login.page.ts` is the sign-in page. Routes live in `src/app/app.routes.ts`. |

## 2. Design rules (the UI must look professional, not AI-generated)

* Calm, dense, information-first (think Stripe / Linear / GOV.UK). No gradients, no glow, no
  emoji, no "sparkles" icons. Icons: `@lucide/angular`, 16px. The Coach uses `ListChecks`, the Judge
  `Scale`, verified evidence `ShieldCheck`, funding `Coins`/`TrendingUp`, awards `Trophy`/`Award`.
* Colour has meaning: navy = action/brand, green = funding/money, gold = awards and proposal
  evidence, plum = AI, red = danger. Never use colour alone — pair with text or an icon.
* Numbers: `.num` / tabular figures, right-aligned in tables, money via `money()`.
* Every page: breadcrumbs + `pf-page-header` (one `<h1>`), loading skeletons, empty states with a
  next action, error `pf-notice` with retry. Forms show field errors from `ApiError.field`.
* Every mutation: disable while pending, toast success (`ToastService`), toast or inline error with
  the server's message. Destructive actions use `ConfirmService`. Audited actions use `requireReason`.
* Mobile: layouts collapse to one column at < 1024px; tables in `[pfTableWrap]` scroll horizontally.
* Accessibility: labels on every control, `aria-live` for AI progress, focus returns after
  dialogs (the CDK does this), visible focus rings, keyboard operable cards (use buttons/links).
* Use `.quote` + `pf-quote` for rubric and proposal quotations, and `pf-highlighted-text` to show a
  quote inside the proposal using its character offsets.
* Use `ConfirmService`, `pf-dialog`, `pf-drawer` — never `window.confirm/alert`.
* Charts (evaluation lab): small SVG chart components (`features/evaluation/charts.ts`), colours
  from CSS variables, labelled axes, a text summary next to every chart.

## 3. Routes and the API behind them

All API paths are under `/api`. Check exact request/response shapes in `src/app/core/api-types.ts`.

### Public (src/app/pages/auth/…)
| Route | Purpose | API |
|---|---|---|
| `/login` | done | `POST /auth/login`, `GET /demo/accounts`, `POST /demo/login` |
| `/signup` | student self sign-up (university email) | `POST /auth/signup` (shows `dev_link` in demo/console mode) |
| `/verify-email/[token]` | confirm email | `POST /auth/verify-email` |
| `/forgot-password`, `/reset-password/[token]` | reset | `POST /auth/forgot-password`, `POST /auth/reset-password` |
| `/invite/[token]` | accept invite: set name + password | `GET /auth/invite/{token}`, `POST /auth/invite/{token}/accept` |

### Admin
| `/admin` | lecturer accounts: stats, table (status active/invited/deactivated, campaigns, last sign-in), add lecturer dialog (shows copyable invite link in console mode), deactivate (confirm + Undo toast → reactivate), resend invite, notice "What an admin cannot reach" | `/admin/lecturers…` |
| `/admin/system` | AI configuration (coach/judge provider, model, family, preset, warnings/errors incl. NFR3), "Test connection" buttons, database/pgvector, storage, email, embedding model, job queue, demo mode | `GET /admin/system`, `POST /admin/system/test-ai` |

### Lecturer
| `/lecturer` | dashboard: greeting, next-step card, stats, campaign cards (status, dates, description, funding meter, teams, raised, days left, Manage) | `GET /campaigns` |
| `/lecturer/campaigns/new` | creation wizard: Details → Funding rules → Scoring (Graded/Separate prize; weights with the survey evidence: 56.0% of students want funding outside the grade, 4 of 7 lecturers chose ≤10%) → Visibility & privacy (funding visibility modes, backer visibility, anonymised display, external investors, ranking after publication) → Data notice & retention → Review. Option "Start from a previous campaign" (clone). Then go to the campaign's Rubric tab. | `POST /campaigns`, `POST /campaigns/{id}/clone` |
| `/lecturer/campaigns/[id]` | header (status, dates, days left, lifecycle stepper Draft→Open→Funding→Locked→Review→Published, primary next action). Tabs (`?tab=`): **overview** (stats, funding by team without rank medals during the campaign, setup checklist with progress and CTAs, wallet completion), **teams** (table, Form team dialog with email chips: Enter/comma adds, Backspace removes; join codes copy; members; submission status; remove team → confirm + refund note), **investors** (table with wallet usage meters; invite dialog; remove), **rubric** (upload rubric → parsed criteria review table (edit title/max/weight/descriptor) → quality warnings → Confirm; brief upload + section preview; "Retrieval, not memory" notice), **settings** (editable; reason required after draft; money settings locked once funding started), **integrity** (reciprocity flags + team-flow graph, sanitisation flags, keyword-stuffing flags, wallet completion), **audit** (table, filter, verify chain, export CSV), **controls** (lifecycle transitions with confirm dialogs, reopen with reason, archive, start a new cohort) | `/campaigns/{id}`, `/overview`, `/teams`, `/investors`, `/rubric…`, `/brief`, `/integrity`, `/audit…`, `/transition`, `/clone` |
| `/lecturer/campaigns/[id]/judging` | locked state while draft/open/funding; run panel (AI config label, NFR3 block reason, Run AI Judge); live progress (ProgressLines from judge_progress events); results table (rank, team, rubric score, funding, composite, AI-proposed award, final award select (moving an award takes it from its holder), complete?, escalations) with row link to the scorecard; trust checks; "Where each score came from" stacked bars (rubric vs funding contribution); reciprocity warning; Confirm and publish (dialog lists awards + acknowledge integrity checkbox); revise after publish (reason); podium once published | `/campaigns/{id}/judging`, `/judging/runs`, `/judge-runs/{id}/…`, `/awards/…` |
| `/lecturer/campaigns/[id]/judging/[teamId]` | award review console for one team (IR Figure 55): each criterion with score, rubric quote and proposal quote side by side, the proposal passage highlighted in context, attempts and flags, escalated criteria ("no verifiable quotation found") with Mark manually, Override score dialog (new score, reason category, reason text), override history | `/campaigns/{id}/judging/teams/{team_id}`, `/judge-scores/{id}/override` |
| `/lecturer/campaigns/[id]/evaluation` | Evaluation lab (IR 3.8): run consistency / order / length studies, charts and tables of results with pass/fail against each study's failure condition, citation audit (sample + verdict buttons), blind marking grid (no AI scores shown) + agreement statistics, fairness audit, retrieval benchmark table, export ZIP | `/campaigns/{id}/evaluation…` |

### Student (`/student/c/[cid]/…`)
| `/student` | no campaign yet → join a team with a code; else redirect to the room | `POST /auth/join` |
| `room` | hero (status, team, campaign, idea, lecturer, days left, raised, backers, submitted x/3); next-step notice; submission card (proposal / slides / video slots: upload, replace, remove, processing state, version history); pitch card editor (idea, summary, 3 highlights; FR16); funding card (visibility-aware, named backers only when allowed); "What happens next" timeline (lifecycle); **Pitch Coach panel** (Check my draft — current proposal or pasted text; Ask a question; progress lines; hints grouped by status not addressed / thin / addressed with rubric quote and draft quote; "N hints withheld by the integrity filter"; refusal explanation (what you asked / why / what the Coach can do); rate-limit counter; history); "What you are marked on" rubric card; team members + join code; low-visibility request; data notice acknowledgement | `/teams/{id}/room`, `/teams/{id}/submission…`, `/teams/{id}/pitch`, `/teams/{id}/coach/…`, `/campaigns/{id}/rubric`, `/me/notices/{cid}` |
| `browse` | wallet summary + FR15 progress ("back at least N teams"), search, filter All/Backed/Not yet, sort (only the options the API returns; default shuffled — no leaderboard while running, FR21), pitch cards (TeamMark, name or "Team T04", idea, summary preview, funding meter or "totals hidden" note, You put in, at cap/backed/your team tags, View pitch) | `GET /campaigns/{id}/pitches` |
| `teams/[tid]` | pitch page: summary card, highlights, members (unless anonymised), video embed, slides/proposal (read the full proposal in a dialog/drawer), funding card + blockers (your team / closed / cap reached / no money), Invest dialog (wallet, already here, room left, amount + slider + quick chips + Max, CapMeter preview, effect preview, server errors), your position, withdraw an investment | `GET /teams/{id}/pitch`, `GET /teams/{id}/proposal`, `POST /campaigns/{id}/investments`, `POST /investments/{id}/withdraw` |
| `wallet` | stats, completion progress, holdings vs cap, history with withdraw | `GET /campaigns/{id}/wallet` |
| `results` | not-yet state; podium (2nd · 1st · 3rd, your team tagged, funding prize in separate-prize mode); own scorecard with quotes; own rank; ranking order (no other teams' scores); "Disagree with a score?" notice; Print | `GET /campaigns/{id}/results` |

### Investor (`/investor/c/[cid]/…`)
`browse`, `teams/[tid]` (same components as students), `portfolio` (allocated, invested, remaining, teams at cap, concentration note, holdings with cap meters, history table → open pitch, withdraw, "Why the cap exists" notice), `results` (podium, teams you backed with hit rate — never rubric scores).

### Everyone
`/profile`: identity card, account details per role, wallet card(s), change password, optional
self-declared background for the fairness audit (NFR6: language background, domestic/international,
explicit consent, delete), data notices, session (switch account in demo mode, sign out).

## 4. Features from the original prototype that must survive
Demo accounts + one-click sign-in · remember email · show/hide password · per-field errors ·
guided tour with "Take me there" · account switcher · reset demo data · dark/light theme ·
breadcrumbs · campaign context card · wallet badge in the top bar · lock icon on Judging while
running · next-step card · setup checklist · form team with email chips · invite investor ·
replace rubric/brief files · close/reopen/archive with confirm dialogs · Undo toast after
removing a lecturer/team/investor · AI thinking/progress lines · Check my draft again ·
pitch cards with tags · search/filter/sort · invest modal with slider, quick chips, cap meter and
preview · portfolio with cap meters and history · expandable scorecards · award select ·
Confirm and announce · Re-run · trust checks · score composition bars · podium · print results ·
profile with wallet card · skip link, focus rings, Escape to close, reduced motion, print styles.
