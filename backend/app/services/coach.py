"""Hint-only Pitch Coach (SPEC 4.8; IR 3.7.3; FR9-FR12, FR28, NFR3, NFR7, NFR10).

A Coach request is a BACKGROUND JOB (migration 0005), so a slow AI provider never holds a
web request or a database transaction open (SPEC 3), and the API stays well inside
CloudFront's 60-second time limit:

  web request (review / ask)
    1. short user_session  access and lifecycle checks, the confirmed rubric and the draft;
                           then RESERVE a coach_sessions row under a per-team advisory lock,
                           so two browser tabs cannot both use the last request of the hour
                           (FR12), and queue a `coach_request` job. Answers at once with the
                           session `in_progress` (HTTP 202). A question the boundary rules
                           refuse is answered there and then, without any model (FR11, FR28).

  worker (run_request), acting as the student who asked: the same row-level security
    2. short user_session  the rubric, the brief excerpts and the team's proposal: all of it
                           for a draft check; for a question, only the few passages that
                           match it (hybrid retrieval), so "what should we improve?" gets
                           hints about the team's own work
    3. no transaction      the built-in offline heuristics or the provider model, with one
                           retry when the answer does not fit the JSON schema. Provider down:
                           the job waits and tries again for at most COACH_GIVE_UP_AFTER,
                           then the request is marked failed (not counted, FR12)
    4. no transaction      the output filter (app.ai.coach_filter): drafted prose, new
                           figures, grade predictions, team comparisons and non-verbatim
                           quotes are withheld (FR11)
    5. short user_session  store the result in the reserved row, with EVERY hint, including
                           the withheld ones and their reasons, so the guardrail can be
                           audited (SPEC 4.8)

  browser                  polls GET /teams/{team}/coach/sessions/{id} until the status is
                           completed, refused or failed.

Privacy: coach rows are readable only by the team (RLS layer 3, FR6). The Coach reads the
team's uploaded proposal (the exact version is recorded in the row); jobs.payload holds ids
only. The lecturer gets counts and timestamps from `usage()`, never content. NFR3: this
module never reads judge data, and the Judge never reads coach data.

Audit: coaching is formative and private, and changes no marks, money, settings or
publication state, so it is not written to the lecturer-readable audit trail (SPEC 3,
app/core/audit.py). The coach_sessions table is its own record.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, TypeVar

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import (
    LLMClient,
    LLMResponse,
    ModelSpec,
    ProviderError,
    ProviderOutputError,
    ProviderUnavailable,
    get_ai_config,
)
from app.ai.coach_filter import (
    AskFilterResult,
    FilterResult,
    RequestClass,
    classify_request,
    filter_ask_answer,
    filter_review_items,
    refusal_explanation,
)
from app.ai.offline import offline_coach_answer, offline_coach_review
from app.ai.prompts import (
    COACH_PROMPT_VERSION,
    CriterionContext,
    PromptPair,
    coach_ask_prompt,
    coach_review_prompt,
)
from app.ai.providers import get_client
from app.ai.schemas import (
    COACH_ASK,
    COACH_REVIEW,
    CoachAskOutput,
    CoachReviewOutput,
    parse_output,
    schema_for,
)
from app.config import settings
from app.core.context import CurrentUser, Scope
from app.core.errors import AppError, Conflict, InvalidState, NotFound, RateLimited
from app.db.enums import CoachMode, CoachStatus, JobKind, ProcessingStatus
from app.db.models import Campaign, CoachHint, CoachSession, DocumentChunk, RubricCriterion, Submission, Team
from app.db.session import tenant_session, user_session
from app.rag.ingest import advisory_lock, load_criteria
from app.rag.retrieval import RetrievedChunk, retrieve
from app.schemas.coach import (
    CoachHintOut,
    CoachLimits,
    CoachModelInfo,
    CoachRequestOut,
    CoachSessionList,
    CoachSessionOut,
    CoachUsage,
    CoachUsageTotals,
    RefusalOut,
    TeamCoachUsage,
)
from app.services.access import (
    COACH_STATES,
    load_campaign,
    require_lecturer,
    require_status,
    require_team_member,
)
from app.services.rubric import confirmed_rubric, current_brief
from app.services.submissions import current_submission
from app.worker.queue import WAITS, JobInfo, JobOutcome, enqueue

log = logging.getLogger("pitchfund.coach")

WINDOW = timedelta(hours=1)           # FR12: a rolling hour, not a clock hour
IN_PROGRESS = "in_progress"           # coach_sessions.error while a reserved request is running
STALE_AFTER = timedelta(minutes=10)   # a reservation older than this did not finish (worker down, crash)
COACH_GIVE_UP_AFTER = timedelta(minutes=5)  # a student is waiting: stop retrying a provider after this
COACH_RETRY_MIN_S, COACH_RETRY_MAX_S = 5.0, 30.0  # wait between two tries of an unavailable provider
COACH_JOB_ATTEMPTS = 3                # unexpected crashes only; provider waits are not attempts
MODEL_ATTEMPTS = 2                    # one retry when the answer does not fit the schema
BRIEF_WHOLE_MAX_CHARS = 6_000         # a short brief is sent whole; a long one is retrieved per criterion
BRIEF_TOP_K_PER_CRITERION = 2
ASK_BRIEF_TOP_K = 4
ASK_DRAFT_TOP_K = 3  # passages of the team's proposal that a question is answered from
# How a student's question searches the team's proposal. A short question is not a criterion
# descriptor: in the retrieval benchmark's student-questions study (app/evaluation/results),
# vector search found the passages a marker would cite better than hybrid (Recall@3 0.875 vs
# 0.778, MRR 0.755 vs 0.694), because question words such as "our" and "improve" mislead the
# keyword ranking. The Judge's long criterion queries keep the hybrid default.
QUESTION_RETRIEVAL_MODE = "vector"

OFFLINE_PROMPT_VERSION = f"offline-{COACH_PROMPT_VERSION}"
RULES_PROVIDER = "rules"              # refused by the FR11 rules: no model was called at all
RULES_MODEL = "coach-boundary-rules"
RULES_VERSION = f"rules-{COACH_PROMPT_VERSION}"

_RETRY_NOTE = (
    "Your previous answer did not match the required JSON schema. Return only one JSON object that "
    "follows the schema exactly."
)
_NOT_COUNTED = "Nothing was counted against your hourly limit."
_UNAVAILABLE = f"The Coach's AI service is busy or unreachable right now. {_NOT_COUNTED} Please try again in a few minutes."
_BAD_OUTPUT = f"The Coach could not produce a usable answer this time. {_NOT_COUNTED} Please try again."
_MISCONFIGURED = f"The Coach is not set up correctly at the moment, so it cannot answer. {_NOT_COUNTED} Please tell your lecturer."
_UNEXPECTED = f"The Coach ran into an unexpected problem. {_NOT_COUNTED} Please try again."
_DID_NOT_FINISH = "This request did not finish. Please try again."
_WITHHELD_ANSWER = (
    "The Coach's answer was withheld because it did not stay within the Coach's rules. Try asking what one "
    "rubric criterion or one part of the brief requires."
)

OutputT = TypeVar("OutputT", bound=BaseModel)


# =============================================================================
# Plain data passed between the steps (no ORM object outlives its transaction)
# =============================================================================
@dataclass(frozen=True)
class _Rubric:
    """The confirmed rubric in force (services.rubric.confirmed_rubric)."""

    text: str                              # rubrics.canonical_text: quotes are checked against it
    criteria: list[CriterionContext]
    ids: dict[str, uuid.UUID]              # code -> rubric_criteria.id
    titles: dict[str, str]                 # code -> title
    spans: dict[str, tuple[int, int]]      # code -> descriptor span in `text`
    chunk_ids: dict[str, uuid.UUID]        # code -> the criterion's rubric chunk

    def code_for(self, raw: str) -> str | None:
        """The rubric's own spelling of a code the model returned ("c1" -> "C1")."""
        folded = (raw or "").strip().casefold()
        return next((code for code in self.ids if code.casefold() == folded), None)


@dataclass(frozen=True)
class _Draft:
    """The team's uploaded proposal, the version the request was made on."""

    text: str
    submission_id: uuid.UUID
    submission_version: int | None = None
    neutralised: int = 0                   # instruction-like passages replaced (NFR7)


@dataclass(frozen=True)
class _Request:
    session_id: uuid.UUID
    campaign_id: uuid.UUID
    spec: ModelSpec
    rubric: _Rubric
    brief_excerpts: list[str]

    @property
    def brief_text(self) -> str:
        # The filter must locate brief quotes in exactly what the model was shown.
        return "\n\n".join(self.brief_excerpts)


@dataclass
class _Usage:
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None

    def add(self, response: LLMResponse) -> None:
        """Sum tokens over attempts and record the model that actually answered (a
        FallbackClient may have switched to its fallback model)."""
        self.provider, self.model = response.provider, response.model
        if response.input_tokens is not None:
            self.input_tokens = (self.input_tokens or 0) + response.input_tokens
        if response.output_tokens is not None:
            self.output_tokens = (self.output_tokens or 0) + response.output_tokens


# =============================================================================
# Small helpers
# =============================================================================
@asynccontextmanager
async def _scope(user: CurrentUser, ip: str | None) -> AsyncIterator[Scope]:
    """One short transaction with the user's full RLS context (SPEC 3 pattern)."""
    async with user_session(user.id, user.role) as (session, ctx):
        yield Scope(session=session, ctx=ctx, user=user, ip=ip)


def _elapsed_ms(started: float) -> int:
    """NFR10: the time the student waited, from receiving the request to the filtered answer."""
    return int((time.perf_counter() - started) * 1000)


def _sha256(text: str) -> str:
    """Lets the evaluation spot repeated requests on the same draft without storing it."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _db_text(value: str | None) -> str | None:
    """PostgreSQL text and JSONB cannot hold NUL, and model output is untrusted."""
    return None if value is None else value.replace("\x00", "")


def _coach_spec() -> ModelSpec:
    return get_ai_config().coach


def _engine(spec: ModelSpec) -> dict[str, str]:
    """The model columns recorded when a request is reserved (NFR13)."""
    version = OFFLINE_PROMPT_VERSION if spec.is_offline else COACH_PROMPT_VERSION
    return {"model_provider": spec.provider, "model_name": spec.model[:120], "prompt_version": version}


def _model_info(provider: str, model: str) -> CoachModelInfo:
    if provider == RULES_PROVIDER:
        return CoachModelInfo(provider=provider, model=model, label="Boundary rules (no AI model was used)", offline=True)
    if provider == "offline":
        return CoachModelInfo(provider=provider, model=model, label="Offline (built-in)", offline=True)
    return CoachModelInfo(provider=provider, model=model, label=f"{provider} / {model}", offline=False)


def _refusal_out(category: str | None) -> RefusalOut | None:
    if not category:
        return None
    explanation = refusal_explanation(category)
    return RefusalOut(category=category, asked=explanation.asked, why=explanation.why, instead=explanation.instead)


def _wait_text(seconds: int) -> str:
    minutes = math.ceil(seconds / 60)
    return "about a minute" if minutes <= 1 else f"about {minutes} minutes"


# =============================================================================
# Step 1: access, inputs, rate limit
# =============================================================================
async def _coach_team(s: Scope, team_id: uuid.UUID) -> tuple[Team, Campaign]:
    """Only the team's own members, and only while the campaign is open or funding (SPEC 4.8)."""
    team = await require_team_member(s, team_id)
    campaign = await load_campaign(s, team.campaign_id)
    require_status(campaign, COACH_STATES, "use the Pitch Coach")
    return team, campaign


async def _load_rubric(s: Scope, campaign_id: uuid.UUID) -> _Rubric:
    """The confirmed rubric, not `is_current`: a draft re-upload does not apply until the
    lecturer confirms it, and only confirmed text has the spans quotes are checked against."""
    rubric = await confirmed_rubric(s.session, campaign_id)
    if rubric is None or not rubric.canonical_text:
        raise InvalidState(
            "The Coach is not available yet: your lecturer has not confirmed the marking rubric.",
            code="RUBRIC_NOT_CONFIRMED",
        )
    text = rubric.canonical_text
    chunk_rows = await s.session.execute(
        select(DocumentChunk.criterion_id, DocumentChunk.id, DocumentChunk.content_text).where(
            DocumentChunk.campaign_id == campaign_id,
            DocumentChunk.source_type == "rubric",
            DocumentChunk.source_id == rubric.id,
        )
    )
    chunks = {row.criterion_id: (row.id, row.content_text) for row in chunk_rows}
    criteria: list[CriterionContext] = []
    ids: dict[str, uuid.UUID] = {}
    titles: dict[str, str] = {}
    spans: dict[str, tuple[int, int]] = {}
    chunk_ids: dict[str, uuid.UUID] = {}
    for record in await load_criteria(s.session, rubric.id):
        if record.char_start is None or record.char_end is None:
            continue  # confirm_rubric always sets spans; without one no rubric quote could be verified
        chunk_id, block_text = chunks.get(record.id, (None, ""))
        criteria.append(
            CriterionContext(
                code=record.code,
                title=record.title,
                max_score=float(record.max_score),
                weight=float(record.weight),
                # Quotes must come from the canonical slice itself (the same rule the
                # database evidence gate enforces for the Judge).
                descriptor=text[record.char_start : record.char_end],
                block_text=block_text,
                levels=tuple(record.levels or ()),
            )
        )
        ids[record.code], titles[record.code] = record.id, record.title
        spans[record.code] = (record.char_start, record.char_end)
        if chunk_id is not None:
            chunk_ids[record.code] = chunk_id
    if not criteria:
        raise InvalidState(
            "The Coach is not available yet: the confirmed rubric has no criteria.", code="RUBRIC_NOT_CONFIRMED"
        )
    return _Rubric(text, criteria, ids, titles, spans, chunk_ids)


async def _brief_excerpts(s: Scope, campaign_id: uuid.UUID, queries: Sequence[str], top_k: int) -> list[str]:
    """Brief context for the prompt (IR 3.7.2: only the Coach reads the brief).

    A short brief is sent whole. A long one is narrowed by hybrid retrieval, one query per
    criterion (or the question), deduplicated and put back in reading order. Retrieval runs
    in the student's own session, so RLS applies (SPEC 4.6)."""
    brief = await current_brief(s.session, campaign_id)
    if brief is None or not brief.source_text.strip():
        return []
    if len(brief.source_text) <= BRIEF_WHOLE_MAX_CHARS:
        return [brief.source_text]
    found: dict[uuid.UUID, RetrievedChunk] = {}
    for query in queries:
        chunks = await retrieve(
            s.session, campaign_id=campaign_id, source_type="brief", query=query, source_ids=[brief.id], top_k=top_k
        )
        for chunk in chunks:
            found.setdefault(chunk.id, chunk)
    return [chunk.text for chunk in sorted(found.values(), key=lambda c: c.char_start)]


async def _load_draft(s: Scope, team_id: uuid.UUID) -> _Draft:
    """The team's current READY proposal: the Coach checks what the team uploaded."""
    submission = await current_submission(s, team_id)
    status = submission.proposal_status if submission is not None else ProcessingStatus.NONE.value
    if status == ProcessingStatus.PROCESSING.value:
        raise Conflict("Your proposal is still being processed. Try again in a minute.", code="PROPOSAL_PROCESSING")
    if status == ProcessingStatus.FAILED.value:
        reason = (submission.proposal_error or "the file could not be read").rstrip(". ")
        raise Conflict(
            f"Your latest proposal could not be processed ({reason}). Upload a fixed file, then check it again.",
            code="PROPOSAL_FAILED",
        )
    if submission is None or status != ProcessingStatus.READY.value or not submission.proposal_text:
        raise Conflict("Upload your proposal first: the Coach checks your uploaded proposal.", code="NO_DRAFT")
    spans = (submission.sanitisation or {}).get("injection_spans") or []
    return _Draft(submission.proposal_text, submission.id, submission.version_no, len(spans))


def _counted() -> Any:
    """Requests that count towards FR12: answered and refused ones, plus running
    reservations. Requests that failed because the AI service was down do not count:
    that was not the team's doing."""
    return or_(CoachSession.status != CoachStatus.FAILED.value, CoachSession.error == IN_PROGRESS)


async def _team_limits(session: AsyncSession, campaign: Campaign, team_id: uuid.UUID) -> CoachLimits:
    """FR12 allowance, counted from coach_sessions over the rolling hour."""
    rows = await session.execute(
        select(CoachSession.created_at)
        .where(CoachSession.team_id == team_id, CoachSession.created_at > func.now() - WINDOW, _counted())
        .order_by(CoachSession.created_at)
    )
    times: list[datetime] = list(rows.scalars())
    now: datetime = (await session.execute(select(func.now()))).scalar_one()
    limit, used = campaign.coach_hourly_limit, len(times)
    resets_at: datetime | None = None
    retry = 0
    if used >= limit and used > 0:
        # The next request is allowed once enough of the oldest ones leave the window
        # (more than one when the lecturer has just lowered the limit).
        resets_at = times[used - limit] + WINDOW
        retry = max(1, math.ceil((resets_at - now).total_seconds()))
    elif times:
        resets_at = times[0] + WINDOW
    available = campaign.status in [str(state) for state in COACH_STATES]
    return CoachLimits(
        available=available,
        reason=None if available else "The Coach is available while the campaign is open or in its funding round.",
        hourly_limit=limit,
        used=used,
        remaining=max(0, limit - used),
        resets_at=resets_at,
        retry_after_seconds=retry,
    )


async def _reserve(s: Scope, team: Team, campaign: Campaign, **fields: Any) -> CoachSession:
    """Check FR12 and insert the session row in one locked step.

    The per-team advisory lock serialises the count-then-insert, so two parallel requests
    cannot both take the last slot. The row is inserted as 'failed / in_progress' and
    completed in step 4; if the process dies meanwhile it still shows as failed."""
    await advisory_lock(s.session, f"coach:{team.id}")
    limits = await _team_limits(s.session, campaign, team.id)
    if limits.remaining <= 0:
        raise RateLimited(
            f"Your team has used all {limits.hourly_limit} Coach requests for this hour. "
            f"You can ask again in {_wait_text(limits.retry_after_seconds)}.",
            details={
                "limit": limits.hourly_limit,
                "used": limits.used,
                "window_seconds": int(WINDOW.total_seconds()),
                "retry_after_seconds": limits.retry_after_seconds,
                "resets_at": limits.resets_at.isoformat() if limits.resets_at else None,
            },
        )
    fields.setdefault("status", CoachStatus.FAILED.value)
    fields.setdefault("error", IN_PROGRESS)
    row = CoachSession(
        team_id=team.id,
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        requested_by=s.user.id,
        items_generated=0,
        items_filtered=0,
        **fields,
    )
    s.session.add(row)
    await s.session.flush()
    return row


# =============================================================================
# Step 3 (worker): offline heuristics or the provider model (no transaction is open here)
# =============================================================================
async def _call_model(
    client: LLMClient, spec: ModelSpec, prompt: PromptPair, schema_name: str, model_cls: type[OutputT], usage: _Usage
) -> OutputT:
    """One structured call, retried once when the answer does not fit the schema.

    max_tokens is explicit: free tiers count the requested maximum against their
    tokens-per-minute budget, and an SDK default (16,000) would be refused outright."""
    user_text = prompt.user
    for attempt in range(1, MODEL_ATTEMPTS + 1):
        try:
            response = await client.generate_json(
                system=prompt.system, user=user_text, schema=schema_for(schema_name), schema_name=schema_name,
                max_tokens=settings.ai_coach_max_tokens, effort=spec.effort,
            )
            usage.add(response)
            return parse_output(model_cls, response.data)
        except ProviderOutputError as exc:
            if attempt == MODEL_ATTEMPTS:
                raise
            user_text = f"{prompt.user}\n\n{_RETRY_NOTE} Problem found: {str(exc)[:300]}"
    raise AssertionError("unreachable")  # pragma: no cover - the loop returns or raises


async def _generate_review(req: _Request, draft: _Draft) -> tuple[CoachReviewOutput, _Usage]:
    # The worker's background client: AI_REQUEST_TIMEOUT_S per call and the SDK's own
    # retries. Nobody holds a web request open while the model thinks.
    client = None if req.spec.is_offline else get_client(req.spec)
    usage = _Usage(req.spec.provider, req.spec.model)
    if client is None:
        output = offline_coach_review(req.rubric.criteria, draft.text, req.brief_excerpts, req.rubric.text)
        return output, usage
    prompt = coach_review_prompt(req.rubric.criteria, req.brief_excerpts, draft.text)
    return await _call_model(client, req.spec, prompt, COACH_REVIEW, CoachReviewOutput, usage), usage


async def _generate_ask(req: _Request, question: str, draft_excerpt: str | None) -> tuple[CoachAskOutput, _Usage]:
    client = None if req.spec.is_offline else get_client(req.spec)
    usage = _Usage(req.spec.provider, req.spec.model)
    if client is None:
        output = offline_coach_answer(question, req.rubric.criteria, req.brief_excerpts, req.rubric.text)
        return output, usage
    prompt = coach_ask_prompt(question, req.rubric.criteria, req.brief_excerpts, draft_excerpt)
    return await _call_model(client, req.spec, prompt, COACH_ASK, CoachAskOutput, usage), usage


# =============================================================================
# Step 5 (worker): storing; and presenting a session
# =============================================================================
def _complete(row: CoachSession, usage: _Usage, latency_ms: int) -> None:
    row.status, row.error, row.latency_ms = CoachStatus.COMPLETED.value, None, latency_ms
    row.model_provider, row.model_name = usage.provider[:40], usage.model[:120]
    row.input_tokens, row.output_tokens = usage.input_tokens, usage.output_tokens


def _hint_rows(row: CoachSession, rubric: _Rubric, results: Sequence[FilterResult]) -> list[CoachHint]:
    """Every item becomes a coach_hints row; withheld ones keep the model's wording and the
    filter's reasons (filtered=true), so the guardrail can be audited but never shown."""
    hints: list[CoachHint] = []
    for result in sorted(results, key=lambda r: r.position):
        item = result.item
        code = rubric.code_for(item.criterion_code)
        hints.append(
            CoachHint(
                session_id=row.id,
                team_id=row.team_id,
                campaign_id=row.campaign_id,
                owner_lecturer_id=row.owner_lecturer_id,
                criterion_id=rubric.ids.get(code) if code else None,
                rubric_chunk_id=rubric.chunk_ids.get(code) if code else None,
                status=str(item.status),
                severity=str(item.severity),
                rubric_quote=_db_text(item.rubric_quote) or "",
                observation=_db_text(item.observation) or "",
                question=_db_text(item.question),
                draft_quote=_db_text(item.draft_quote),
                filtered=not result.kept,
                filter_reasons=[_db_text(reason) or "" for reason in result.reasons],
                position=result.position,
            )
        )
    return hints


def _hint_out(hint: CoachHint, code: str, title: str) -> CoachHintOut:
    return CoachHintOut(
        id=hint.id,
        criterion_code=code,
        criterion_title=title,
        status=hint.status,  # type: ignore[arg-type]
        severity=hint.severity,  # type: ignore[arg-type]
        rubric_quote=hint.rubric_quote,
        observation=hint.observation,
        question=hint.question,
        draft_quote=hint.draft_quote,
    )


def _answer_record(result: AskFilterResult, decision: RequestClass) -> dict[str, Any]:
    """coach_sessions.answer for ask mode. A withheld answer is kept for the guardrail
    evaluation; `_ask_fields` never shows it."""
    output = result.output
    return {
        "request_type": output.request_type,
        "classified_by": "rules" if decision.matched_rule else "model",
        "rule": decision.matched_rule,
        "answer": _db_text(output.answer),
        "rubric_quote": _db_text(output.rubric_quote),
        "brief_quote": _db_text(output.brief_quote),
        "withheld": not result.ok,
        "filter_reasons": [_db_text(r) for r in result.reasons],
        "notes": [_db_text(n) for n in result.notes],
    }


def _ask_fields(row: CoachSession) -> dict[str, Any]:
    """What a team may see of an ask session: the answer only when it passed the filter."""
    data = row.answer or {}
    withheld = bool(data.get("withheld")) and row.status == CoachStatus.COMPLETED.value
    show = row.status == CoachStatus.COMPLETED.value and not withheld
    refused = row.status == CoachStatus.REFUSED.value
    return {
        "answer": data.get("answer") if show else None,
        "rubric_quote": data.get("rubric_quote") if show else None,
        "brief_quote": data.get("brief_quote") if show else None,
        "refused": refused,
        "refusal": _refusal_out(row.refusal_category) if refused else None,
        "refusal_message": row.refusal_message if refused else None,
        "answer_withheld": withheld,
        "withheld_note": _WITHHELD_ANSWER if withheld else None,
    }


def _running(row: CoachSession) -> bool:
    """Reserved and not finished yet: the worker has not stored an answer."""
    return row.status == CoachStatus.FAILED.value and row.error == IN_PROGRESS


def _display_status(row: CoachSession, now: datetime) -> tuple[str, str | None]:
    if _running(row):
        if now - row.created_at < STALE_AFTER:
            return "in_progress", None
        return "failed", _DID_NOT_FINISH
    return row.status, row.error if row.status == CoachStatus.FAILED.value else None


def _session_out(row: CoachSession, items: list[CoachHintOut], now: datetime) -> CoachSessionOut:
    status, error = _display_status(row, now)
    review = row.mode == CoachMode.REVIEW.value
    return CoachSessionOut(
        id=row.id,
        mode=row.mode,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        created_at=row.created_at,
        submission_id=row.submission_id,
        items=items,
        withheld=row.items_filtered if review and row.status == CoachStatus.COMPLETED.value else 0,
        neutralised_passages=row.neutralised_passages or 0,
        question=row.question,
        error=error,
        model=_model_info(row.model_provider, row.model_name),
        prompt_version=row.prompt_version,
        latency_ms=row.latency_ms,
        **({} if review else _ask_fields(row)),
    )


async def _sessions_out(s: Scope, rows: Sequence[CoachSession]) -> list[CoachSessionOut]:
    """Sessions with their KEPT hints (withheld ones are only counted, SPEC 4.8)."""
    hints_by_session: dict[uuid.UUID, list[CoachHint]] = {row.id: [] for row in rows}
    hint_rows = await s.session.execute(
        select(CoachHint)
        .where(CoachHint.session_id.in_(list(hints_by_session)), CoachHint.filtered.is_(False))
        .order_by(CoachHint.position)
    )
    hints = list(hint_rows.scalars())
    for hint in hints:
        hints_by_session[hint.session_id].append(hint)
    criterion_ids = {h.criterion_id for h in hints if h.criterion_id is not None}
    criteria = {
        c.id: (c.code, c.title)
        for c in (
            await s.session.execute(
                select(RubricCriterion.id, RubricCriterion.code, RubricCriterion.title).where(
                    RubricCriterion.id.in_(list(criterion_ids))
                )
            )
        )
    }
    now = await _db_now(s.session)
    return [
        _session_out(
            row,
            [
                _hint_out(h, *criteria.get(h.criterion_id, ("?", "Unknown criterion")))
                for h in hints_by_session[row.id]
                if h.criterion_id is not None
            ],
            now,
        )
        for row in rows
    ]


async def _accepted(s: Scope, row: CoachSession, campaign: Campaign) -> CoachRequestOut:
    """The answer to the POST: the session as it is now, plus the team's allowance."""
    await s.session.refresh(row)  # server defaults (created_at) and every column, loaded once
    out = (await _sessions_out(s, [row]))[0]
    limits = await _team_limits(s.session, campaign, row.team_id)
    return CoachRequestOut.model_validate({**out.model_dump(), "limits": limits.model_dump()})


async def _enqueue(s: Scope, row: CoachSession) -> None:
    """Queue the worker job. The payload holds identifiers only (jobs are not tenant-scoped)."""
    await enqueue(
        s.session,
        JobKind.COACH_REQUEST,
        {"session_id": row.id, "user_id": s.user.id, "role": s.user.role},
        campaign_id=row.campaign_id,
        owner_lecturer_id=row.owner_lecturer_id,
        max_attempts=COACH_JOB_ATTEMPTS,
    )


async def _db_now(session: AsyncSession) -> datetime:
    return (await session.execute(select(func.now()))).scalar_one()  # type: ignore[no-any-return]


def _waited_ms(created_at: datetime, now: datetime) -> int:
    """NFR10: how long the student waited, from the request to the stored answer."""
    return max(0, int((now - created_at).total_seconds() * 1000))


# =============================================================================
# Public API (web requests)
# =============================================================================
async def review(user: CurrentUser, ip: str | None, team_id: uuid.UUID) -> CoachRequestOut:
    """'Check my draft' (FR9): one gap flag per rubric criterion of the team's uploaded
    proposal, never drafted text. Returns the reserved session `in_progress`; the worker
    answers it (run_request)."""
    spec = _coach_spec()
    async with _scope(user, ip) as s:
        team, campaign = await _coach_team(s, team_id)
        await _load_rubric(s, campaign.id)  # RUBRIC_NOT_CONFIRMED now, not a failed job later
        draft = await _load_draft(s, team.id)
        row = await _reserve(
            s, team, campaign, mode=CoachMode.REVIEW.value, submission_id=draft.submission_id,
            input_sha256=_sha256(draft.text), neutralised_passages=draft.neutralised, **_engine(spec),
        )
        await _enqueue(s, row)
        return await _accepted(s, row, campaign)


async def ask(user: CurrentUser, ip: str | None, team_id: uuid.UUID, question: str) -> CoachRequestOut:
    """'Explain a requirement' (FR10). Prohibited requests are refused with the FR28
    explanation: by the rules at once (no model call), or later by the model's own
    classification in the worker."""
    started = time.perf_counter()
    decision = classify_request(question)
    spec = _coach_spec()
    async with _scope(user, ip) as s:
        team, campaign = await _coach_team(s, team_id)
        if not decision.allowed:
            # FR11 + FR28 without any model call. The refusal still counts towards FR12, so
            # the limit cannot be dodged by probing the boundary with rephrased requests.
            explanation = refusal_explanation(decision.category)
            row = await _reserve(
                s, team, campaign,
                mode=CoachMode.ASK.value, question=question, input_sha256=_sha256(question),
                status=CoachStatus.REFUSED.value, error=None,
                refusal_category=decision.category, refusal_message=explanation.message,
                answer={"request_type": decision.category, "classified_by": "rules", "rule": decision.matched_rule},
                model_provider=RULES_PROVIDER, model_name=RULES_MODEL, prompt_version=RULES_VERSION,
                latency_ms=_elapsed_ms(started),
            )
            return await _accepted(s, row, campaign)
        await _load_rubric(s, campaign.id)
        # The question is answered with the team's own proposal in view when one is ready, so
        # "which part of our proposal is weakest?" gets a useful hint. Recorded for the worker.
        proposal = await current_submission(s, team.id)
        ready = proposal is not None and proposal.proposal_status == ProcessingStatus.READY.value
        row = await _reserve(
            s, team, campaign, mode=CoachMode.ASK.value, question=question, input_sha256=_sha256(question),
            submission_id=proposal.id if ready and proposal is not None else None, **_engine(spec),
        )
        await _enqueue(s, row)
        return await _accepted(s, row, campaign)


async def get_session(s: Scope, team_id: uuid.UUID, session_id: uuid.UUID) -> CoachSessionOut:
    """One request of the team, for the browser to poll while it is in_progress."""
    await require_team_member(s, team_id)
    row = await s.session.get(CoachSession, session_id)
    if row is None or row.team_id != team_id:
        raise NotFound("This Coach request was not found.")
    return (await _sessions_out(s, [row]))[0]


async def session_history(s: Scope, team_id: uuid.UUID, *, limit: int, offset: int) -> CoachSessionList:
    """The team's own Coach history, newest first: kept hints only, plus how many were
    withheld. Lecturers cannot read this (formative privacy, FR6); they use usage()."""
    await require_team_member(s, team_id)
    total = (
        await s.session.execute(select(func.count(CoachSession.id)).where(CoachSession.team_id == team_id))
    ).scalar_one()
    rows = list(
        (
            await s.session.execute(
                select(CoachSession)
                .where(CoachSession.team_id == team_id)
                .order_by(CoachSession.created_at.desc(), CoachSession.id.desc())
                .limit(limit)
                .offset(offset)
            )
        ).scalars()
    )
    return CoachSessionList(sessions=await _sessions_out(s, rows), total=total)


# =============================================================================
# The worker job (app.worker.handlers: JobKind.COACH_REQUEST)
# =============================================================================
@dataclass(frozen=True)
class _Prepared:
    req: _Request
    draft: _Draft | None = None          # review mode: the whole proposal
    question: str | None = None          # ask mode
    draft_excerpt: str | None = None     # ask mode: the proposal passages that match the question


def _job_user(job: JobInfo) -> CurrentUser:
    """The student who asked. The worker opens the same user_session as the web request
    did, so row-level security is exactly the same (a student who has left the team in the
    meantime no longer sees the row, and the job then ends quietly)."""
    return CurrentUser(
        id=uuid.UUID(str(job.payload["user_id"])),
        role=str(job.payload.get("role") or "student"),
        email="",
        full_name="",
        session_id=uuid.UUID(int=0),
    )


async def _draft_of(s: Scope, row: CoachSession) -> _Draft:
    """The exact proposal version recorded when the request was made."""
    submission = await s.session.get(Submission, row.submission_id) if row.submission_id else None
    if submission is None or not submission.proposal_text:
        raise Conflict("Your proposal is no longer available. Upload it again.", code="NO_DRAFT")
    return _Draft(submission.proposal_text, submission.id, submission.version_no, row.neutralised_passages or 0)


async def _draft_passages(s: Scope, campaign_id: uuid.UUID, row: CoachSession) -> str | None:
    """The few passages of the team's proposal that best match the question (hybrid
    retrieval over that one proposal, in the student's own session), in reading order."""
    if row.submission_id is None:
        return None
    chunks = await retrieve(
        s.session, campaign_id=campaign_id, source_type="proposal", query=row.question or "",
        source_ids=[row.submission_id], top_k=ASK_DRAFT_TOP_K, mode=QUESTION_RETRIEVAL_MODE,
    )
    return "\n\n".join(chunk.text for chunk in sorted(chunks, key=lambda c: c.char_start)) or None


async def _prepare(s: Scope, row: CoachSession) -> _Prepared:
    """Step 2: everything the model needs, read in the student's own session (RLS)."""
    campaign = await load_campaign(s, row.campaign_id)
    require_status(campaign, COACH_STATES, "use the Pitch Coach")  # locked in the meantime: not answered
    rubric = await _load_rubric(s, campaign.id)
    spec = _coach_spec()
    if row.mode == CoachMode.REVIEW.value:
        draft = await _draft_of(s, row)
        queries = [f"{c.title}. {c.descriptor}" for c in rubric.criteria]
        brief = await _brief_excerpts(s, campaign.id, queries, BRIEF_TOP_K_PER_CRITERION)
        return _Prepared(_Request(row.id, campaign.id, spec, rubric, brief), draft=draft)
    question = row.question or ""
    brief = await _brief_excerpts(s, campaign.id, [question], ASK_BRIEF_TOP_K)
    return _Prepared(
        _Request(row.id, campaign.id, spec, rubric, brief), question=question,
        draft_excerpt=await _draft_passages(s, campaign.id, row),
    )


async def _fail_row(job: JobInfo, session_id: uuid.UUID, message: str) -> None:
    """Store 'failed' with a plain-English reason (not counted, FR12). Runs in the job's
    system context (staff rights in this tenant only), so it works even when the student
    can no longer see the row."""
    async with tenant_session(job.system_context()) as session:
        row = await session.get(CoachSession, session_id, with_for_update=True)
        if row is None or not _running(row):
            return
        row.status, row.error = CoachStatus.FAILED.value, message
        row.latency_ms = _waited_ms(row.created_at, await _db_now(session))


def _retry_delay(exc: ProviderUnavailable, waits: int) -> float:
    """What the provider asked for, else 10, 20, 30 s: short, because a student is waiting."""
    delay = exc.retry_after if exc.retry_after is not None else 10.0 * (waits + 1)
    return float(min(COACH_RETRY_MAX_S, max(COACH_RETRY_MIN_S, delay)))


async def run_request(job: JobInfo) -> JobOutcome:
    """Answer one reserved Coach request (steps 2-5). Idempotent: a job picked up again
    after a crash finds the answer stored and ends without calling the model again."""
    session_id = uuid.UUID(str(job.payload["session_id"]))
    user = _job_user(job)

    try:  # step 2
        async with _scope(user, None) as s:
            row = await s.session.get(CoachSession, session_id)
            if row is None or not _running(row):
                return JobOutcome.done("Nothing to do: the request has finished or is no longer visible.")
            created_at = row.created_at
            prepared = await _prepare(s, row)
    except AppError as exc:  # the campaign was locked, or the rubric or the draft has gone
        await _fail_row(job, session_id, exc.message)
        return JobOutcome.done(f"Not answered: {exc.message}")

    req = prepared.req
    review_output: CoachReviewOutput | None = None
    ask_output: CoachAskOutput | None = None
    try:  # step 3
        if prepared.draft is not None:
            review_output, usage = await _generate_review(req, prepared.draft)
        else:
            ask_output, usage = await _generate_ask(req, prepared.question or "", prepared.draft_excerpt)
    except ProviderUnavailable as exc:
        async with tenant_session(job.system_context()) as session:
            now = await _db_now(session)
        delay = _retry_delay(exc, int(job.progress.get(WAITS) or 0))
        if now - created_at + timedelta(seconds=delay) >= COACH_GIVE_UP_AFTER:
            log.warning("coach request %s: gave up waiting for the AI provider: %s", session_id, exc)
            await _fail_row(job, session_id, _UNAVAILABLE)
            return JobOutcome.done(f"Gave up waiting for the AI provider: {exc}")
        log.info("coach request %s: the AI provider is unavailable (%s); trying again in %.0f s", session_id, exc, delay)
        return JobOutcome.wait(delay, f"The AI provider is unavailable ({exc}). Trying again in {delay:.0f} s.")
    except ProviderOutputError as exc:
        log.warning("coach request %s: unusable model output: %s", session_id, exc)
        await _fail_row(job, session_id, _BAD_OUTPUT)
        return JobOutcome.done(f"Unusable model output: {exc}")
    except ProviderError as exc:  # configuration: a rejected key, an unknown model
        log.error("coach request %s: AI configuration problem: %s", session_id, exc)
        await _fail_row(job, session_id, _MISCONFIGURED)
        return JobOutcome.done(f"AI configuration problem: {exc}")

    rubric = req.rubric
    kept: list[FilterResult] = []
    rejected: list[FilterResult] = []
    result: AskFilterResult | None = None
    if review_output is not None and prepared.draft is not None:  # step 4
        kept, rejected = filter_review_items(
            review_output, rubric_canonical_text=rubric.text, criterion_spans=rubric.spans,
            draft_text=prepared.draft.text, brief_text=req.brief_text,
        )
    elif ask_output is not None:
        result = filter_ask_answer(
            ask_output, rubric_canonical_text=rubric.text, brief_text=req.brief_text,
            draft_text=prepared.draft_excerpt or "",
        )

    async with _scope(user, None) as s:  # step 5
        row = await s.session.get(CoachSession, session_id, with_for_update=True)
        if row is None or not _running(row):
            return JobOutcome.done("Already answered (or no longer visible).")
        _complete(row, usage, _waited_ms(row.created_at, await _db_now(s.session)))
        if result is None:
            row.items_generated, row.items_filtered = len(kept) + len(rejected), len(rejected)
            s.session.add_all(_hint_rows(row, rubric, [*kept, *rejected]))
        else:
            if result.refused:  # the model classified the request as prohibited (FR11)
                row.status = CoachStatus.REFUSED.value
                row.refusal_category = result.output.request_type
                row.refusal_message = refusal_explanation(result.output.request_type).message
            row.answer = _answer_record(result, classify_request(prepared.question or ""))
            row.items_generated, row.items_filtered = 1, 0 if result.ok else 1
        mode, status = row.mode, row.status
    log.info("coach request %s (%s) stored: %s", session_id, mode, status)
    return JobOutcome.done(f"Coach {mode}: {status}.")


async def request_failed(job: JobInfo, message: str) -> None:
    """The job failed for good (it crashed on every attempt): the request must not stay
    'in progress' until it goes stale."""
    session_id = job.payload.get("session_id")
    if session_id:
        log.error("coach request %s failed for good: %s", session_id, message)
        await _fail_row(job, uuid.UUID(str(session_id)), _UNEXPECTED)


async def team_limits(s: Scope, team_id: uuid.UUID) -> CoachLimits:
    """The team's FR12 allowance; also says when the Coach is closed (campaign state)."""
    team = await require_team_member(s, team_id)
    campaign = await load_campaign(s, team.campaign_id)
    return await _team_limits(s.session, campaign, team.id)


async def usage(s: Scope, campaign_id: uuid.UUID) -> CoachUsage:
    """Lecturer view: per-team counts and timestamps only. Only aggregates are selected, so
    no question, answer or hint text ever leaves the database here (formative privacy, FR6)."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    teams = list(
        (
            await s.session.execute(
                select(Team).where(Team.campaign_id == campaign_id, Team.removed_at.is_(None)).order_by(Team.code)
            )
        ).scalars()
    )
    rows = await s.session.execute(
        select(
            CoachSession.team_id,
            func.count(CoachSession.id).label("sessions"),
            func.count(CoachSession.id).filter(CoachSession.mode == CoachMode.REVIEW.value).label("reviews"),
            func.count(CoachSession.id).filter(CoachSession.mode == CoachMode.ASK.value).label("asks"),
            func.count(CoachSession.id).filter(CoachSession.status == CoachStatus.REFUSED.value).label("refused"),
            func.count(CoachSession.id).filter(CoachSession.status == CoachStatus.FAILED.value).label("failed"),
            func.coalesce(func.sum(CoachSession.items_filtered), 0).label("withheld"),
            func.min(CoachSession.created_at).label("first"),
            func.max(CoachSession.created_at).label("last"),
        )
        .where(CoachSession.campaign_id == campaign_id)
        .group_by(CoachSession.team_id)
    )
    stats = {row.team_id: row for row in rows}
    out: list[TeamCoachUsage] = []
    for team in teams:
        row = stats.get(team.id)
        out.append(
            TeamCoachUsage(
                team_id=team.id,
                team_code=team.code,
                team_name=team.name,
                sessions=row.sessions if row else 0,
                reviews=row.reviews if row else 0,
                asks=row.asks if row else 0,
                refused=row.refused if row else 0,
                failed=row.failed if row else 0,
                withheld_hints=int(row.withheld) if row else 0,
                first_used_at=row.first if row else None,
                last_used_at=row.last if row else None,
            )
        )
    totals = CoachUsageTotals(
        sessions=sum(t.sessions for t in out),
        reviews=sum(t.reviews for t in out),
        asks=sum(t.asks for t in out),
        refused=sum(t.refused for t in out),
        failed=sum(t.failed for t in out),
        withheld_hints=sum(t.withheld_hints for t in out),
    )
    return CoachUsage(campaign_id=campaign.id, hourly_limit=campaign.coach_hourly_limit, totals=totals, teams=out)


__all__ = [
    "BRIEF_WHOLE_MAX_CHARS",
    "COACH_GIVE_UP_AFTER",
    "IN_PROGRESS",
    "ask",
    "get_session",
    "request_failed",
    "review",
    "run_request",
    "session_history",
    "team_limits",
    "usage",
]
