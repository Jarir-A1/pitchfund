"""The AI Judge: judging runs and the background job that scores them
(SPEC 4.9; IR 3.7.4; FR22-FR24, NFR3-NFR5, NFR13, NFR14).

A run scores every (submission, criterion) pair as an INDEPENDENT task: one model call per
task, in a seeded random order of submissions and criteria, so no proposal benefits from
being read first or next to a weak one (NFR5). Each task:

    retrieve the top-k chunks of THAT proposal for the criterion (hybrid RAG)
    -> judge_prompt (rubric text + excerpts as delimited data)
    -> model (or the offline judge) -> JudgeOutput {evidence_found, score, two quotations}
    -> evidence gate (judge_gate.check_judge_output): both quotations must be found
       character for character, the score must be in range
    -> on failure: retry with a stricter instruction naming the failure (max
       settings.judge_max_attempts); "no evidence" escalates at once
    -> store `verified` (exact substrings + offsets; the DB trigger re-checks them) or
       `escalated` (score NULL, failure_log) for the lecturer to mark (FR24).

Transactions are never held across a model call: retrieval and every write use their
own short session. The job is resumable and idempotent - tasks already stored for the run
are skipped - so a provider outage only pauses a run (`waiting_for_model`, NFR14).
"""

from __future__ import annotations

import asyncio
import logging
import random
import secrets
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import (
    LLMClient,
    ModelSpec,
    ProviderConfigError,
    ProviderOutputError,
    ProviderUnavailable,
    get_ai_config,
)
from app.ai.judge_gate import NO_EVIDENCE, GateResult, check_judge_output
from app.ai.offline import offline_judge
from app.ai.prompts import JUDGE_PROMPT_VERSION, CriterionContext, judge_prompt
from app.ai.providers import get_client
from app.ai.schemas import JUDGE_SCORE, JudgeOutput, parse_output, schema_for
from app.api.deps import Scope
from app.config import settings
from app.core import audit, events
from app.core.errors import AppError, Conflict, InvalidState, NotFound
from app.db.enums import (
    CampaignStatus,
    JobKind,
    ProcessingStatus,
    RunPurpose,
    RunStatus,
    ScoreStatus,
    SourceType,
)
from app.db.models import (
    Campaign,
    JudgeRun,
    JudgeScore,
    ProbeVariant,
    Rubric,
    RubricCriterion,
    ScoreOverride,
    Submission,
    Team,
)
from app.db.session import SecurityContext, tenant_session
from app.rag import embeddings
from app.rag.retrieval import CANDIDATES_PER_RETRIEVER, RetrievedChunk, retrieve
from app.schemas.judging import JudgeRunOut, JudgingOverview, TrustChecks
from app.services import awards
from app.services.access import JUDGE_STATES, load_campaign, require_lecturer, require_status
from app.services.awards import RUN_ACTIVE_STATES, active_official_run
from app.services.rubric import confirmed_rubric
from app.worker.queue import JobInfo, JobOutcome, cancel_jobs, enqueue, wake_jobs

log = logging.getLogger("pitchfund.judge")

STATUS_LABELS: dict[str, str] = {
    RunStatus.QUEUED: "Queued",
    RunStatus.RUNNING: "Scoring",
    RunStatus.WAITING_FOR_MODEL: "Waiting for the AI provider",
    RunStatus.COMPLETED: "Completed",
    RunStatus.FAILED: "Failed",
    RunStatus.CANCELLED: "Cancelled",
}
MAX_TEMPERATURE = 2.0
MAX_SEED = 2**53 - 1  # a JavaScript-safe integer that also fits BIGINT


# =============================================================================
# Seeded order (NFR5)
# =============================================================================
def submission_order(seed: int, source_ids: Sequence[uuid.UUID | str]) -> list[str]:
    """The run's random order of submissions. Sorting first means the order depends on
    the seed alone, so it can be reproduced from the stored seed (NFR13)."""
    order = sorted(str(i) for i in source_ids)
    random.Random(seed).shuffle(order)
    return order


def criterion_order(seed: int, source_id: uuid.UUID | str, criteria: Sequence[Any]) -> list[Any]:
    """A different, reproducible criterion order for each submission (NFR5). `criteria`
    must be in rubric order; a string seed is hashed deterministically by `random`."""
    order = list(criteria)
    random.Random(f"{seed}:{source_id}").shuffle(order)
    return order


def _short(exc: BaseException, limit: int = 200) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text if len(text) <= limit else text[: limit - 1] + "…"


# =============================================================================
# Starting a run
# =============================================================================
async def _source_ids(
    session: AsyncSession, campaign: Campaign, probe_variant_ids: Sequence[uuid.UUID] | None
) -> tuple[list[uuid.UUID], str]:
    if probe_variant_ids:
        found = (
            await session.execute(
                select(ProbeVariant.id).where(
                    ProbeVariant.id.in_(list(probe_variant_ids)), ProbeVariant.campaign_id == campaign.id
                )
            )
        ).scalars().all()
        if len(set(found)) != len(set(probe_variant_ids)):
            raise NotFound("One of the probe variants does not exist in this campaign.")
        return list(found), "probe_variants"
    # The current, processed proposal of every active team (FR8: only the current version counts).
    rows = await session.execute(
        select(Submission.id)
        .join(Team, Team.id == Submission.team_id)
        .where(
            Submission.campaign_id == campaign.id,
            Submission.is_current.is_(True),
            Submission.proposal_status == ProcessingStatus.READY.value,
            Team.removed_at.is_(None),
        )
    )
    return list(rows.scalars().all()), "submissions"


async def start_run(
    session: AsyncSession,
    ctx: SecurityContext,
    campaign: Campaign,
    *,
    purpose: str = RunPurpose.OFFICIAL.value,
    condition_label: str | None = None,
    temperature: float | None = None,
    run_index: int = 1,
    study_id: uuid.UUID | None = None,
    probe_variant_ids: Sequence[uuid.UUID] | None = None,
    created_by: uuid.UUID | None,
    ip: str | None = None,
) -> JudgeRun:
    """Create a judging run and queue its job. Everything that decides the result is
    recorded on the run (NFR13): model, prompt version, temperature requested and applied,
    embedding model, retrieval parameters, rubric version and the random seed."""
    cfg = get_ai_config()
    blocked = cfg.judge_blocked
    if blocked:
        # NFR3: the Judge must not run on a configuration that breaks the independence rules.
        raise Conflict(f"The AI Judge cannot run with the current AI settings: {blocked}", code="NFR3_BLOCKED")
    require_status(campaign, JUDGE_STATES, "run the AI Judge")
    if temperature is not None and not 0 <= temperature <= MAX_TEMPERATURE:
        raise AppError(
            f"The temperature must be between 0 and {MAX_TEMPERATURE:g}.",
            code="VALIDATION_ERROR",
            field="temperature",
            status_code=422,
        )
    if purpose == RunPurpose.OFFICIAL and await active_official_run(session, campaign.id) is not None:
        raise Conflict(
            "An official judging run is already in progress. Wait for it to finish or cancel it first.",
            code="RUN_IN_PROGRESS",
        )
    rubric = await confirmed_rubric(session, campaign.id)
    criteria = await awards.run_criteria(session, None, campaign.id)
    if rubric is None or not rubric.canonical_text or not criteria or any(c.char_start is None for c in criteria):
        raise InvalidState("The campaign has no confirmed rubric to judge against.", code="NO_RUBRIC")
    sources, source_kind = await _source_ids(session, campaign, probe_variant_ids)
    if not sources:
        raise InvalidState("No team has a processed proposal to judge yet.", code="NO_SUBMISSIONS")

    spec = cfg.judge
    try:
        client = get_client(spec)
    except ProviderConfigError as exc:
        raise Conflict(f"The AI Judge is not configured correctly: {_short(exc)}", code="AI_CONFIG_ERROR") from exc
    # Reasoning models ignore temperature; record what was actually applied (NFR13). The
    # offline judge uses it as seeded noise, so it counts as applied there.
    applied = temperature is not None and (client is None or bool(client.supports_temperature))
    seed = secrets.randbelow(MAX_SEED) + 1
    run = JudgeRun(
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        purpose=str(purpose),
        study_id=study_id,
        condition_label=condition_label,
        run_index=run_index,
        status=RunStatus.QUEUED.value,
        provider=spec.provider,
        model_name=spec.model,
        model_family=spec.family,
        prompt_version=JUDGE_PROMPT_VERSION,
        temperature=Decimal(str(round(temperature, 2))) if temperature is not None else None,
        temperature_applied=applied,
        effort=spec.effort,
        embedding_model=embeddings.model_name(),
        # judge_runs has no rubric column: the rubric version is part of the reproducibility record.
        retrieval_params={
            "mode": settings.retrieval_mode,
            "top_k": settings.retrieval_top_k,
            "rrf_k": settings.rrf_k,
            "candidates_per_retriever": CANDIDATES_PER_RETRIEVER,
            "chunk_tokens": settings.proposal_chunk_tokens,
            "chunk_overlap": settings.proposal_chunk_overlap,
            "max_attempts": settings.judge_max_attempts,
            "rubric_id": str(rubric.id),
            "rubric_version": rubric.version_no,
            "sources": source_kind,
        },
        random_seed=seed,
        submission_order=submission_order(seed, sources),
        total_tasks=len(sources) * len(criteria),
        status_message="Waiting for the background worker to start scoring.",
        created_by=created_by,
    )
    session.add(run)
    await session.flush()
    await enqueue(
        session, JobKind.JUDGE_RUN, {"run_id": run.id}, campaign_id=campaign.id, owner_lecturer_id=campaign.owner_lecturer_id
    )
    await audit.record(
        session,
        ctx,
        "judge.run_started",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="judge_run",
        entity_id=run.id,
        payload={
            "purpose": run.purpose,
            "model": spec.label,
            "prompt_version": run.prompt_version,
            "random_seed": seed,
            "temperature": temperature,
            "total_tasks": run.total_tasks,
        },
        ip=ip,
    )
    await _publish_progress(session, run, "Queued: scoring starts in a moment.")
    return run


async def start_official_run(s: Scope, campaign_id: uuid.UUID) -> JudgeRunOut:
    """POST /campaigns/{id}/judging/runs: the lecturer starts (or re-runs) the official Judge."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    run = await start_run(s.session, s.ctx, campaign, created_by=s.user.id, ip=s.ip)
    return run_out(run)


# =============================================================================
# Run views and controls
# =============================================================================
def run_out(run: JudgeRun) -> JudgeRunOut:
    return JudgeRunOut(
        id=run.id,
        campaign_id=run.campaign_id,
        purpose=run.purpose,
        condition_label=run.condition_label,
        run_index=run.run_index,
        study_id=run.study_id,
        status=run.status,
        status_label=STATUS_LABELS.get(run.status, run.status),
        status_message=run.status_message,
        error=run.error,
        provider=run.provider,
        model_name=run.model_name,
        model_family=run.model_family,
        prompt_version=run.prompt_version,
        temperature=float(run.temperature) if run.temperature is not None else None,
        temperature_applied=run.temperature_applied,
        effort=run.effort,
        embedding_model=run.embedding_model,
        retrieval_params=dict(run.retrieval_params or {}),
        random_seed=run.random_seed,
        submission_order=[str(i) for i in run.submission_order],
        total_tasks=run.total_tasks,
        completed_tasks=run.completed_tasks,
        verified_count=run.verified_count,
        escalated_count=run.escalated_count,
        first_attempt_pass=run.first_attempt_pass,
        total_attempts=run.total_attempts,
        input_tokens=run.input_tokens,
        output_tokens=run.output_tokens,
        progress=round(run.completed_tasks / run.total_tasks, 4) if run.total_tasks else 0.0,
        is_stale=run.is_stale,
        is_active=run.status in RUN_ACTIVE_STATES,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


async def _lecturer_run(s: Scope, run_id: uuid.UUID, *, lock: bool = False) -> tuple[JudgeRun, Campaign]:
    query = select(JudgeRun).where(JudgeRun.id == run_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    run = (await s.session.execute(query)).scalars().first()
    if run is None:  # another lecturer's run is invisible under RLS (NFR1)
        raise NotFound("That judging run does not exist or you do not have access to it.")
    campaign = await load_campaign(s, run.campaign_id)
    require_lecturer(s, campaign)
    return run, campaign


async def get_run(s: Scope, run_id: uuid.UUID) -> JudgeRunOut:
    run, _ = await _lecturer_run(s, run_id)
    return run_out(run)


async def retry_run(s: Scope, run_id: uuid.UUID) -> JudgeRunOut:
    """'Retry now': wake a run that waits for the AI provider or failed (NFR14). Criteria
    already scored are kept; only the missing tasks are sent again."""
    run, campaign = await _lecturer_run(s, run_id, lock=True)
    if run.status not in (RunStatus.WAITING_FOR_MODEL, RunStatus.FAILED, RunStatus.QUEUED):
        raise InvalidState(
            "Only a run that is waiting for the AI provider or has failed can be retried.", code="RUN_NOT_RETRYABLE"
        )
    if run.is_stale:
        raise InvalidState(
            "This run is out of date because investing was reopened. Start a new run instead.", code="STALE_RUN"
        )
    require_status(campaign, JUDGE_STATES, "retry the AI Judge")
    blocked = get_ai_config().judge_blocked
    if blocked:
        raise Conflict(f"The AI Judge cannot run with the current AI settings: {blocked}", code="NFR3_BLOCKED")
    woken = await wake_jobs(s.session, kind=JobKind.JUDGE_RUN, payload_key="run_id", payload_value=str(run.id))
    if woken == 0:
        await enqueue(
            s.session, JobKind.JUDGE_RUN, {"run_id": run.id}, campaign_id=campaign.id, owner_lecturer_id=campaign.owner_lecturer_id
        )
    previous = run.status
    run.status = RunStatus.QUEUED.value
    run.error = None
    run.finished_at = None
    run.status_message = "Retry requested: scoring resumes in a moment. Criteria already scored are kept."
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "judge.run_retried", owner_lecturer_id=campaign.owner_lecturer_id, campaign_id=campaign.id,
        entity_type="judge_run", entity_id=run.id, payload={"from": previous}, ip=s.ip,
    )
    await _publish_progress(s.session, run, run.status_message)
    return run_out(run)


async def cancel_run(s: Scope, run_id: uuid.UUID) -> JudgeRunOut:
    """Stop a run. A task already talking to the model finishes and is stored, then the
    worker sees the cancelled status and stops; the run never produces award proposals."""
    run, campaign = await _lecturer_run(s, run_id, lock=True)
    if run.status not in RUN_ACTIVE_STATES:
        raise InvalidState("Only a queued, running or waiting run can be cancelled.", code="RUN_NOT_ACTIVE")
    previous = run.status
    run.status = RunStatus.CANCELLED.value
    run.finished_at = datetime.now(UTC)
    run.status_message = "Cancelled by the lecturer. Scores already stored are kept for reference only."
    await cancel_jobs(s.session, kind=JobKind.JUDGE_RUN, payload_key="run_id", payload_value=str(run.id))
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "judge.run_cancelled", owner_lecturer_id=campaign.owner_lecturer_id, campaign_id=campaign.id,
        entity_type="judge_run", entity_id=run.id, payload={"from": previous, "completed_tasks": run.completed_tasks}, ip=s.ip,
    )
    await _publish_progress(s.session, run, run.status_message)
    return run_out(run)


async def trust_checks(session: AsyncSession, run: JudgeRun) -> TrustChecks:
    """How well the evidence gate held for a run (FR23, FR24), from the stored rows."""
    has_override = select(ScoreOverride.id).where(ScoreOverride.score_id == JudgeScore.id).exists()
    row = (
        await session.execute(
            select(
                func.count().label("total"),
                func.count().filter(JudgeScore.status == ScoreStatus.VERIFIED.value).label("verified"),
                func.count().filter(JudgeScore.status == ScoreStatus.ESCALATED.value).label("escalated"),
                func.count().filter(JudgeScore.quote_verified.is_(True)).label("db_verified"),
                func.count()
                .filter(JudgeScore.status == ScoreStatus.VERIFIED.value, JudgeScore.attempts == 1)
                .label("first_pass"),
                func.count()
                .filter(
                    JudgeScore.status == ScoreStatus.ESCALATED.value,
                    ~has_override,
                )
                .label("unresolved"),
                func.coalesce(func.sum(JudgeScore.attempts), 0).label("attempts"),
            ).where(JudgeScore.run_id == run.id, JudgeScore.probe_variant_id.is_(None))
        )
    ).one()
    return TrustChecks(
        run_id=run.id,
        first_attempt_pass_rate=round(row.first_pass / row.total, 4) if row.total else None,
        verified=int(row.verified),
        escalated=int(row.escalated),
        unresolved_escalations=int(row.unresolved),
        citations_checked=2 * int(row.db_verified),
        total_attempts=int(row.attempts),
    )


def _start_problem(campaign: Campaign, blocked: str | None, active: JudgeRun | None) -> str | None:
    if blocked:
        return f"The AI Judge cannot run with the current AI settings: {blocked}"
    if campaign.status not in JUDGE_STATES:
        return "The AI Judge runs after submissions are locked (status Locked or Review)."
    if active is not None:
        return "A judging run is already in progress."
    return None


async def overview(s: Scope, campaign_id: uuid.UUID) -> JudgingOverview:
    """GET /campaigns/{id}/judging - the lecturer's judging page."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    cfg = get_ai_config()
    runs = (
        await s.session.execute(
            select(JudgeRun)
            .where(JudgeRun.campaign_id == campaign.id, JudgeRun.purpose == RunPurpose.OFFICIAL.value)
            .order_by(JudgeRun.created_at.desc())
            .limit(20)
        )
    ).scalars().all()
    if campaign.status in JUDGE_STATES:
        # Scoring settings may still change during review; keep the derived numbers current.
        rows = await awards.refresh_proposals(s.session, campaign)
    else:
        rows = await awards.current_awards(s.session, campaign.id)
    proposals_run = await s.session.get(JudgeRun, rows[0].judge_run_id) if rows and rows[0].judge_run_id else None
    trust_run = proposals_run or next((r for r in runs if r.status == RunStatus.COMPLETED), None)
    active = next((r for r in runs if r.status in RUN_ACTIVE_STATES), None)
    blocked = cfg.judge_blocked
    start_problem = _start_problem(campaign, blocked, active)
    publish_problems = await awards.publish_problems(s.session, campaign, rows)
    return JudgingOverview(
        campaign_id=campaign.id,
        campaign_status=campaign.status,
        scoring_mode=campaign.scoring_mode,
        rubric_weight=float(campaign.rubric_weight),
        funding_weight=float(campaign.funding_weight),
        ai_judge_label=cfg.judge.label,
        ai_warnings=list(cfg.warnings),
        blocked_reason=blocked,
        can_start_run=start_problem is None,
        start_problem=start_problem,
        runs=[run_out(r) for r in runs],
        proposals_run_id=proposals_run.id if proposals_run else None,
        proposals=await awards.proposal_rows(s.session, rows),
        trust=await trust_checks(s.session, trust_run) if trust_run else None,
        can_publish=not publish_problems,
        publish_problems=publish_problems,
    )


async def _publish_progress(session: AsyncSession, run: JudgeRun, message: str | None) -> None:
    await events.publish(
        session,
        run.campaign_id,
        "judge_progress",
        {
            "run_id": str(run.id),
            "status": run.status,
            "completed": run.completed_tasks,
            "total": run.total_tasks,
            "message": message,
        },
    )


# =============================================================================
# The background job (worker side)
# =============================================================================
@dataclass(frozen=True)
class _Criterion:
    id: uuid.UUID
    context: CriterionContext
    span: tuple[int, int]
    max_score: Decimal
    query: str


@dataclass(frozen=True)
class _Source:
    id: uuid.UUID  # what the chunks belong to: the submission, or the probe variant
    submission_id: uuid.UUID
    team_id: uuid.UUID
    probe_variant_id: uuid.UUID | None
    text: str
    neutralised: list[Any]


@dataclass(frozen=True)
class _Task:
    source: _Source
    criterion: _Criterion
    position: int  # submission position in the run's random order
    criterion_position: int


@dataclass
class _Plan:
    run_id: uuid.UUID
    campaign_id: uuid.UUID
    owner_id: uuid.UUID
    ctx: SecurityContext
    spec: ModelSpec
    seed: int
    temperature: float | None  # what is SENT: None when the model ignores temperature
    effort: str | None
    mode: str
    top_k: int
    rubric_text: str
    criteria: list[_Criterion]
    tasks: list[_Task]


@dataclass
class _Outcome:
    chunk_ids: list[str]
    attempts: int = 0
    result: GateResult | None = None
    failure_log: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] | None = None
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class _Stop:
    event: asyncio.Event = field(default_factory=asyncio.Event)
    unavailable: ProviderUnavailable | None = None
    config_error: ProviderConfigError | None = None
    crash: BaseException | None = None
    cancelled: bool = False


def _spec_for(run: JudgeRun) -> ModelSpec:
    """The model the run was started with. A run never switches model half-way (NFR13),
    even if the AI settings change while it waits for the provider."""
    current = get_ai_config().judge
    if (current.provider, current.model) == (run.provider, run.model_name):
        return current
    return ModelSpec("judge", run.provider, run.model_name, effort=run.effort, concurrency=current.concurrency)


async def _load_sources(session: AsyncSession, run: JudgeRun) -> list[_Source]:
    ids = [uuid.UUID(str(i)) for i in run.submission_order]
    if run.retrieval_params.get("sources") == "probe_variants":
        rows = await session.execute(
            select(ProbeVariant, Submission.team_id)
            .join(Submission, Submission.id == ProbeVariant.base_submission_id)
            .where(ProbeVariant.id.in_(ids))
        )
        found = {v.id: _Source(v.id, v.base_submission_id, team_id, v.id, v.text, []) for v, team_id in rows.all()}
    else:
        subs = (await session.execute(select(Submission).where(Submission.id.in_(ids)))).scalars().all()
        found = {
            s.id: _Source(s.id, s.id, s.team_id, None, s.proposal_text or "", list((s.sanitisation or {}).get("injection_spans") or []))
            for s in subs
        }
    return [found[i] for i in ids if i in found]  # keep the run's random order


async def _load_criteria(session: AsyncSession, run: JudgeRun) -> tuple[str, list[_Criterion]]:
    rubric = await session.get(Rubric, uuid.UUID(str(run.retrieval_params["rubric_id"])))
    if rubric is None or not rubric.canonical_text:
        raise RuntimeError("the rubric recorded on the run no longer exists")
    rows = await session.execute(
        select(RubricCriterion).where(RubricCriterion.rubric_id == rubric.id).order_by(RubricCriterion.position)
    )
    criteria = []
    for c in rows.scalars().all():
        start, end = int(c.char_start or 0), int(c.char_end or 0)
        # The descriptor is the exact canonical span the DB trigger checks rubric quotes against.
        descriptor = rubric.canonical_text[start:end]
        context = CriterionContext(
            code=c.code,
            title=c.title,
            max_score=float(c.max_score),
            weight=float(c.weight),
            descriptor=descriptor,
            levels=tuple(c.levels or ()),
        )
        criteria.append(_Criterion(c.id, context, (start, end), Decimal(c.max_score), f"{c.title}. {descriptor}"))
    return rubric.canonical_text, criteria


async def _prepare(job: JobInfo) -> _Plan | JobOutcome:
    """Short transaction: load the run, mark it running and list the tasks still to do."""
    run_id = uuid.UUID(str(job.payload["run_id"]))
    ctx = job.system_context()
    async with tenant_session(ctx) as session:
        run = await session.get(JudgeRun, run_id, with_for_update=True)
        if run is None:
            return JobOutcome.done("The judging run no longer exists.")
        if run.status not in RUN_ACTIVE_STATES:
            return JobOutcome.done(f"The run is already {run.status}.")
        campaign = await session.get(Campaign, run.campaign_id)
        if campaign is None or campaign.status not in JUDGE_STATES:
            run.status = RunStatus.CANCELLED.value
            run.finished_at = datetime.now(UTC)
            run.status_message = (
                "Stopped because the campaign is no longer locked or in review (for example, investing was "
                "reopened). Start a new run once submissions are locked again."
            )
            await _publish_progress(session, run, run.status_message)
            return JobOutcome.done(run.status_message)
        rubric_text, criteria = await _load_criteria(session, run)
        sources = await _load_sources(session, run)
        done_rows = await session.execute(
            select(JudgeScore.submission_id, JudgeScore.probe_variant_id, JudgeScore.criterion_id).where(
                JudgeScore.run_id == run.id
            )
        )
        done = {(r.submission_id, r.probe_variant_id, r.criterion_id) for r in done_rows.all()}
        run.status = RunStatus.RUNNING.value
        run.started_at = run.started_at or datetime.now(UTC)
        run.status_message = "Scoring the proposals, one criterion at a time."
        run.error = None
        await _publish_progress(session, run, run.status_message)

        tasks = [
            _Task(source, criterion, position, criterion_position)
            for position, source in enumerate(sources)
            for criterion_position, criterion in enumerate(criterion_order(run.random_seed, source.id, criteria))
            if (source.submission_id, source.probe_variant_id, criterion.id) not in done  # resumable (NFR14)
        ]
        return _Plan(
            run_id=run.id,
            campaign_id=run.campaign_id,
            owner_id=run.owner_lecturer_id,
            ctx=ctx,
            spec=_spec_for(run),
            seed=run.random_seed,
            temperature=float(run.temperature) if (run.temperature is not None and run.temperature_applied) else None,
            effort=run.effort,
            mode=str(run.retrieval_params.get("mode") or settings.retrieval_mode),
            top_k=int(run.retrieval_params.get("top_k") or settings.retrieval_top_k),
            rubric_text=rubric_text,
            criteria=criteria,
            tasks=tasks,
        )


async def _ask(
    plan: _Plan,
    client: LLMClient | None,
    task: _Task,
    chunks: Sequence[RetrievedChunk],
    attempt: int,
    previous: str | None,
    outcome: _Outcome,
) -> JudgeOutput:
    """One answer from the model (or the offline judge). Raises ProviderOutputError when
    the answer is not valid JudgeOutput JSON, ProviderUnavailable when the model is down."""
    started = time.perf_counter()
    try:
        if client is None:
            excerpts = [(str(c.id), c.text, c.char_start, c.char_end) for c in chunks]
            output = offline_judge(
                task.criterion.context, excerpts, task.source.text, seed=plan.seed, temperature=plan.temperature
            )
            outcome.raw = output.model_dump()
            return output
        prompt = judge_prompt(
            task.criterion.context, [(str(c.id), c.text) for c in chunks], attempt=attempt, previous_failure=previous
        )
        response = await client.generate_json(
            system=prompt.system,
            user=prompt.user,
            schema=schema_for(JUDGE_SCORE),
            schema_name=JUDGE_SCORE,
            temperature=plan.temperature,
            effort=plan.effort,
        )
        outcome.input_tokens += response.input_tokens or 0
        outcome.output_tokens += response.output_tokens or 0
        outcome.raw = {"data": response.data, "model": response.model, "request_id": response.request_id}
        return parse_output(JudgeOutput, response.data)
    finally:
        outcome.latency_ms += int((time.perf_counter() - started) * 1000)


async def _judge_task(plan: _Plan, client: LLMClient | None, task: _Task, embedding: list[float] | None) -> _Outcome:
    """Score one (submission, criterion) pair with the evidence gate and retries (FR23, FR24)."""
    async with tenant_session(plan.ctx) as session:  # closed before any model call
        chunks = await retrieve(
            session,
            campaign_id=plan.campaign_id,
            source_type=SourceType.PROPOSAL.value,
            query=task.criterion.query,
            source_ids=[task.source.id],  # only THIS proposal: never another team's text
            top_k=plan.top_k,
            mode=plan.mode,
            query_embedding=embedding,
        )
    outcome = _Outcome(chunk_ids=[str(c.id) for c in chunks])
    spans = [(c.char_start, c.char_end) for c in chunks]
    previous: str | None = None
    for attempt in range(1, settings.judge_max_attempts + 1):
        outcome.attempts = attempt
        try:
            output = await _ask(plan, client, task, chunks, attempt, previous, outcome)
        except ProviderOutputError as exc:
            # Answered, but not in the required shape: retry with the problem spelled out.
            outcome.failure_log.append(
                {"attempt": attempt, "reason": "invalid_output", "message": _short(exc, 600), "problems": ["invalid_output"]}
            )
            previous = str(exc)
            continue
        result = check_judge_output(
            output,
            rubric_canonical_text=plan.rubric_text,
            criterion_span=task.criterion.span,
            proposal_text=task.source.text,
            max_score=task.criterion.max_score,
            criterion_descriptor=task.criterion.context.descriptor,
            retrieved_spans=spans,
            neutralised_spans=task.source.neutralised,
        )
        if result.ok:
            outcome.result = result
            return outcome
        outcome.failure_log.append(result.as_failure(attempt))
        if result.reason == NO_EVIDENCE:
            break  # SPEC 4.9: the model found nothing - the lecturer marks it, no retry
        previous = result.reason
    return outcome


def _score_row(plan: _Plan, task: _Task, outcome: _Outcome) -> JudgeScore:
    row = JudgeScore(
        run_id=plan.run_id,
        submission_id=task.source.submission_id,
        probe_variant_id=task.source.probe_variant_id,
        criterion_id=task.criterion.id,
        team_id=task.source.team_id,
        campaign_id=plan.campaign_id,
        owner_lecturer_id=plan.owner_id,
        max_score=task.criterion.max_score,
        attempts=outcome.attempts,
        failure_log=list(outcome.failure_log),
        retrieved_chunk_ids=outcome.chunk_ids,
        position_in_batch=task.position,
        criterion_position=task.criterion_position,
        latency_ms=outcome.latency_ms,
        input_tokens=outcome.input_tokens or None,
        output_tokens=outcome.output_tokens or None,
        raw_response=outcome.raw,
    )
    result = outcome.result
    if result is not None and result.rubric_match is not None and result.proposal_match is not None:
        # Store the EXACT source substrings at the matched offsets; the trigger re-checks them.
        row.status = ScoreStatus.VERIFIED.value
        row.score = Decimal(str(result.score))
        row.rubric_quote = result.rubric_match.text
        row.rubric_char_start, row.rubric_char_end = result.rubric_match.start, result.rubric_match.end
        row.proposal_quote = result.proposal_match.text
        row.char_start, row.char_end = result.proposal_match.start, result.proposal_match.end
        row.flags = list(result.flags)
    else:
        row.status = ScoreStatus.ESCALATED.value
        row.score = None
        row.flags = []
    return row


async def _insert_score(session: AsyncSession, plan: _Plan, task: _Task, outcome: _Outcome) -> JudgeScore:
    if outcome.result is not None:
        row = _score_row(plan, task, outcome)
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
            return row
        except DBAPIError as exc:
            if "PF_GATE" not in str(exc):
                raise
            # The database's own check disagreed with the application gate. Never store an
            # unverifiable quotation (FR24): escalate instead.
            log.error("run %s: the database refused a verified score: %s", plan.run_id, _short(exc))
            if row in session:
                session.expunge(row)
            outcome.failure_log.append(
                {
                    "attempt": outcome.attempts,
                    "reason": "database_gate",
                    "message": "The database could not match a quotation to the stored text, so the score was not accepted.",
                    "problems": ["database_gate"],
                }
            )
            outcome.result = None
    row = _score_row(plan, task, outcome)
    session.add(row)
    await session.flush()
    return row


async def _store(plan: _Plan, task: _Task, outcome: _Outcome) -> bool:
    """Write one task's score and advance the run's counters in one short transaction.
    Returns False when the lecturer has cancelled the run meanwhile."""
    async with tenant_session(plan.ctx) as session:
        score = await _insert_score(session, plan, task, outcome)
        verified = score.status == ScoreStatus.VERIFIED
        progress = (
            await session.execute(
                update(JudgeRun)
                .where(JudgeRun.id == plan.run_id)
                .values(
                    completed_tasks=JudgeRun.completed_tasks + 1,
                    verified_count=JudgeRun.verified_count + int(verified),
                    escalated_count=JudgeRun.escalated_count + int(not verified),
                    first_attempt_pass=JudgeRun.first_attempt_pass + int(verified and outcome.attempts == 1),
                    total_attempts=JudgeRun.total_attempts + outcome.attempts,
                    input_tokens=JudgeRun.input_tokens + outcome.input_tokens,
                    output_tokens=JudgeRun.output_tokens + outcome.output_tokens,
                )
                .returning(JudgeRun.completed_tasks, JudgeRun.total_tasks, JudgeRun.status)
                .execution_options(synchronize_session=False)
            )
        ).one()
        if not verified:
            last = outcome.failure_log[-1] if outcome.failure_log else {}
            await audit.record(
                session,
                plan.ctx,
                "judge.score_escalated",
                owner_lecturer_id=plan.owner_id,
                campaign_id=plan.campaign_id,
                entity_type="judge_score",
                entity_id=score.id,
                payload={
                    "run_id": plan.run_id,
                    "team_id": task.source.team_id,
                    "criterion": task.criterion.context.code,
                    "attempts": outcome.attempts,
                    "reason": last.get("reason"),
                },
            )
        await events.publish(
            session,
            plan.campaign_id,
            "judge_progress",
            {
                "run_id": str(plan.run_id),
                "status": progress.status,
                "completed": progress.completed_tasks,
                "total": progress.total_tasks,
                "message": f"Scored {progress.completed_tasks} of {progress.total_tasks} criteria.",
            },
        )
    return progress.status != RunStatus.CANCELLED


async def _query_embeddings(plan: _Plan) -> dict[uuid.UUID, list[float] | None]:
    """Embed each criterion query once (outside any transaction), not once per team."""
    if plan.mode == "lexical" or not plan.tasks:
        return {c.id: None for c in plan.criteria}
    return {c.id: await embeddings.embed_query(c.query) for c in plan.criteria}


async def _run_tasks(plan: _Plan, client: LLMClient | None) -> _Stop:
    """Run the tasks with at most `spec.concurrency` model calls at a time."""
    stop = _Stop()
    vectors = await _query_embeddings(plan)
    gate = asyncio.Semaphore(max(1, plan.spec.concurrency))

    async def one(task: _Task) -> None:
        async with gate:
            if stop.event.is_set():
                return
            try:
                outcome = await _judge_task(plan, client, task, vectors.get(task.criterion.id))
                if not await _store(plan, task, outcome):
                    stop.cancelled = True
                    stop.event.set()
            except ProviderUnavailable as exc:
                stop.unavailable = stop.unavailable or exc
                stop.event.set()
            except ProviderConfigError as exc:
                stop.config_error = stop.config_error or exc
                stop.event.set()
            except Exception as exc:  # noqa: BLE001 - re-raised after the other tasks stop
                stop.crash = stop.crash or exc
                stop.event.set()

    await asyncio.gather(*(one(task) for task in plan.tasks))
    return stop


async def _finish_run(plan: _Plan, status: str, message: str, *, error: str | None = None) -> None:
    async with tenant_session(plan.ctx) as session:
        run = await session.get(JudgeRun, plan.run_id, with_for_update=True)
        if run is None or run.status not in RUN_ACTIVE_STATES:
            return
        run.status = status
        run.status_message = message
        run.error = error
        if status in (RunStatus.FAILED, RunStatus.CANCELLED):
            run.finished_at = datetime.now(UTC)
        await _publish_progress(session, run, message)


async def _wait_for_model(plan: _Plan, job: JobInfo, exc: ProviderUnavailable) -> JobOutcome:
    """NFR14: keep everything scored so far and try again later, never fail the campaign."""
    delay = float(min(600, 30 * 2 ** min(max(job.attempts - 1, 0), 4)))
    message = (
        f"The AI provider is not available right now ({_short(exc)}). Scores already stored are kept and "
        f"PitchFund retries automatically in about {max(1, round(delay / 60))} min. You can also press Retry now."
    )
    await _finish_run(plan, RunStatus.WAITING_FOR_MODEL.value, message)
    return JobOutcome.wait(delay, message)


async def _fail_run(plan: _Plan, exc: ProviderConfigError) -> JobOutcome:
    """Waiting cannot fix a wrong key or model name: fail with an actionable message."""
    message = (
        f"The AI Judge could not use the model: {_short(exc)}. Check the Judge provider settings "
        "(API key and model name), then press Retry."
    )
    await _finish_run(plan, RunStatus.FAILED.value, message, error=message)
    return JobOutcome.fail(message)


async def _complete(plan: _Plan) -> JobOutcome:
    """All tasks stored: reconcile the counters from the rows, close the run and (for an
    official run) propose awards from it."""
    async with tenant_session(plan.ctx) as session:
        run = await session.get(JudgeRun, plan.run_id, with_for_update=True)
        if run is None or run.status not in RUN_ACTIVE_STATES:
            return JobOutcome.done("The run was closed while scoring.")
        counts = (
            await session.execute(
                select(
                    func.count().label("total"),
                    func.count().filter(JudgeScore.status == ScoreStatus.VERIFIED.value).label("verified"),
                    func.count()
                    .filter(JudgeScore.status == ScoreStatus.VERIFIED.value, JudgeScore.attempts == 1)
                    .label("first_pass"),
                    func.coalesce(func.sum(JudgeScore.attempts), 0).label("attempts"),
                    func.coalesce(func.sum(JudgeScore.input_tokens), 0).label("input_tokens"),
                    func.coalesce(func.sum(JudgeScore.output_tokens), 0).label("output_tokens"),
                ).where(JudgeScore.run_id == run.id)
            )
        ).one()
        run.completed_tasks = int(counts.total)
        run.verified_count = int(counts.verified)
        run.escalated_count = int(counts.total) - int(counts.verified)
        run.first_attempt_pass = int(counts.first_pass)
        run.total_attempts = int(counts.attempts)
        run.input_tokens, run.output_tokens = int(counts.input_tokens), int(counts.output_tokens)
        run.status = RunStatus.COMPLETED.value
        run.finished_at = datetime.now(UTC)
        run.status_message = (
            f"Finished: {run.verified_count} criteria verified, {run.escalated_count} escalated for you to mark."
        )
        campaign = await session.get(Campaign, run.campaign_id)
        proposed = False
        if (
            run.purpose == RunPurpose.OFFICIAL
            and not run.is_stale
            and campaign is not None
            and campaign.status in (CampaignStatus.LOCKED, CampaignStatus.REVIEW)
        ):
            await awards.propose_awards(session, campaign, run)
            proposed = True
        await audit.record(
            session,
            plan.ctx,
            "judge.run_completed",
            owner_lecturer_id=run.owner_lecturer_id,
            campaign_id=run.campaign_id,
            entity_type="judge_run",
            entity_id=run.id,
            payload={
                "verified": run.verified_count,
                "escalated": run.escalated_count,
                "first_attempt_pass": run.first_attempt_pass,
                "awards_proposed": proposed,
            },
        )
        await _publish_progress(session, run, run.status_message)
        message = run.status_message
        progress = {"completed": run.completed_tasks, "total": run.total_tasks}
    return JobOutcome.done(message, progress=progress)


async def _execute(job: JobInfo) -> JobOutcome:
    prepared = await _prepare(job)
    if isinstance(prepared, JobOutcome):
        return prepared
    plan = prepared
    try:
        client = get_client(plan.spec)
    except ProviderConfigError as exc:
        return await _fail_run(plan, exc)
    stop = await _run_tasks(plan, client)
    if stop.cancelled:
        return JobOutcome.done("The run was cancelled.")
    if stop.config_error is not None:
        return await _fail_run(plan, stop.config_error)
    if stop.unavailable is not None:
        return await _wait_for_model(plan, job, stop.unavailable)
    if stop.crash is not None:
        raise stop.crash
    return await _complete(plan)


async def execute_run(job: JobInfo) -> JobOutcome:
    """Entry point of the JUDGE_RUN job handler. An unexpected error is re-raised so the
    queue retries the job (scored tasks are kept); the run shows what happened."""
    try:
        outcome = await _execute(job)
    except Exception as exc:
        await _note_crash(job, exc)
        raise
    await _save_job_outcome(job, outcome)
    return outcome


async def _save_job_outcome(job: JobInfo, outcome: JobOutcome) -> None:
    """Workaround for a bug in the shared app/worker/runner.py `_finish`: it binds the
    status parameter both to the varchar column and to `IN ('done', 'failed')`, which
    PostgreSQL rejects ("inconsistent types deduced for parameter"), so no job outcome is
    ever saved and the job stays `running` until the 15-minute stale-lock recovery. Without
    this, a run waiting for the model would not resume on time (NFR14). Writing the same
    values first is harmless once the runner is fixed (it then writes them again)."""
    status = {"done": "done", "failed": "failed", "waiting": "waiting", "retry": "queued"}[outcome.status]
    if outcome.status in ("retry", "waiting") and job.attempts >= job.max_attempts:
        status = "failed"
    async with tenant_session(SecurityContext.system(())) as session:
        await session.execute(
            text(
                "UPDATE jobs SET status = :status, run_after = now() + make_interval(secs => :delay), "
                "locked_at = NULL, locked_by = NULL, last_error = :error, updated_at = now(), "
                "finished_at = CASE WHEN :finished THEN now() ELSE NULL END "
                "WHERE id = :id AND status = 'running'"
            ),
            {
                "status": status,
                "delay": float(outcome.delay_s),
                "error": outcome.message if outcome.status != "done" else None,
                "finished": status in ("done", "failed"),
                "id": job.id,
            },
        )


async def _note_crash(job: JobInfo, exc: BaseException) -> None:
    try:
        async with tenant_session(job.system_context()) as session:
            run = await session.get(JudgeRun, uuid.UUID(str(job.payload["run_id"])), with_for_update=True)
            if run is None or run.status not in RUN_ACTIVE_STATES:
                return
            if job.attempts >= job.max_attempts:
                run.status = RunStatus.FAILED.value
                run.finished_at = datetime.now(UTC)
                run.error = f"Scoring stopped after repeated internal errors: {_short(exc)}"
                run.status_message = "The run failed. Press Retry to continue from the criteria already scored."
            else:
                run.status_message = "Scoring was interrupted by an internal error and resumes automatically."
            await _publish_progress(session, run, run.status_message)
    except Exception:  # pragma: no cover - never hide the original error
        log.exception("could not record the crash of judge run job %s", job.id)


__all__ = [
    "STATUS_LABELS",
    "cancel_run",
    "criterion_order",
    "execute_run",
    "get_run",
    "overview",
    "retry_run",
    "run_out",
    "start_official_run",
    "start_run",
    "submission_order",
    "trust_checks",
]
