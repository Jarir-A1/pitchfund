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
       settings.judge_max_attempts); "no evidence" first gets ONE second look with more
       excerpts (settings.judge_wide_top_k), then escalates
    -> store `verified` (exact substrings + offsets; the DB trigger re-checks them) or
       `escalated` (score NULL, failure_log) for the lecturer to mark (FR24).

Transactions are never held across a model call: retrieval and every write use their
own short session. The job is resumable and idempotent - tasks already stored for the run
are skipped - so a provider outage only pauses a run (`waiting_for_model`, NFR14).

Paying only for wanted work: before every task a cheap query checks that the run is still
active and current, that the campaign is still locked or in review, and that this worker
still holds the job's lock (app.worker.runner); every score write re-checks the lock in
its own transaction, so a run is never scored twice by two workers.

Which teams are judged (FR22): every active team's CURRENT proposal must be processed. An
official run refuses to start while a proposal is still processing (PROPOSALS_PROCESSING);
a team whose proposal failed or that has none is recorded on the run as excluded, with the
reason, so the lecturer sees why it has no score instead of a silent 0.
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
from sqlalchemy.exc import DBAPIError, IntegrityError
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
from app.config import settings
from app.core import audit, events
from app.core.context import Scope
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
from app.rag.ingest import embed_missing_chunks
from app.rag.retrieval import CANDIDATES_PER_RETRIEVER, RetrievedChunk, retrieve
from app.rag.text import approx_tokens
from app.schemas.judging import ExcludedTeam, JudgeRunOut, JudgingOverview, TrustChecks
from app.services import awards
from app.services.access import JUDGE_STATES, load_campaign, require_lecturer, require_status
from app.services.awards import RUN_ACTIVE_STATES, active_official_run
from app.services.rubric import confirmed_rubric
from app.worker.queue import (
    WAITS,
    JobInfo,
    JobOutcome,
    cancel_jobs,
    enqueue,
    wait_budget,
    wait_delay,
    wait_progress,
    waiting_since,
    wake_jobs,
)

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
# The official Judge scores at temperature 0.0 (when the model accepts a temperature), so its
# verdict is as repeatable as the model allows, and the evaluation lab can count the official
# run as the first repeat of its consistency study instead of paying for one more run.
OFFICIAL_TEMPERATURE = 0.0
ORDER_DRAWS = 200  # seeds tried when a study run needs a submission order not used before


# =============================================================================
# Seeded order (NFR5)
# =============================================================================
def submission_order(seed: int, source_ids: Sequence[uuid.UUID | str]) -> list[str]:
    """The run's random order of submissions. Sorting first means the order depends on
    the seed alone, so it can be reproduced from the stored seed (NFR13)."""
    order = sorted(str(i) for i in source_ids)
    random.Random(seed).shuffle(order)
    return order


def counterbalanced_seed(source_ids: Sequence[uuid.UUID | str], avoid_orders: Sequence[Sequence[str]]) -> int:
    """A random seed whose submission order differs from the orders already used by the
    other runs of a study (counterbalancing, NFR5). It prefers an order that no run has used;
    when every order is taken (two proposals, three runs) it still differs from the last one,
    so a proposal's position changes from run to run."""
    seed = secrets.randbelow(MAX_SEED) + 1
    if not avoid_orders or len(source_ids) < 2:
        return seed
    used = {tuple(str(i) for i in order) for order in avoid_orders}
    last = tuple(str(i) for i in avoid_orders[-1])
    fallback: int | None = None
    for _ in range(ORDER_DRAWS):
        order = tuple(submission_order(seed, source_ids))
        if order not in used:
            return seed
        if fallback is None and order != last:
            fallback = seed
        seed = secrets.randbelow(MAX_SEED) + 1
    return fallback or seed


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
# Why a team is not judged in a run (stored on the run: retrieval_params["excluded_teams"]).
EXCLUDED_NO_SUBMISSION = "no_submission"
EXCLUDED_NO_PROPOSAL = "no_proposal"
EXCLUDED_PROPOSAL_FAILED = "proposal_failed"
EXCLUDED_PROPOSAL_PROCESSING = "proposal_processing"  # evaluation studies only; official runs refuse to start


def _excluded(team: Team, reason: str, message: str) -> dict[str, Any]:
    return {"team_id": str(team.id), "team_code": team.code, "team_name": team.name, "reason": reason, "message": message}


async def _team_sources(
    session: AsyncSession, campaign: Campaign, purpose: str
) -> tuple[list[uuid.UUID], list[dict[str, Any]]]:
    """The current, processed proposal of every active team (FR8: only the current version
    counts), and the teams that cannot be judged, each with its reason (FR22).

    An official run must judge every team that submitted, so it refuses to start while a
    current proposal is still being processed: starting anyway would give that team no
    score at all. A study run (NFR4/NFR5 evaluation) records such a team as excluded."""
    teams = (
        await session.execute(
            select(Team).where(Team.campaign_id == campaign.id, Team.removed_at.is_(None)).order_by(Team.code)
        )
    ).scalars().all()
    current = {
        s.team_id: s
        for s in (
            await session.execute(
                select(Submission).where(Submission.campaign_id == campaign.id, Submission.is_current.is_(True))
            )
        ).scalars()
    }
    ready: list[uuid.UUID] = []
    excluded: list[dict[str, Any]] = []
    processing: list[Team] = []
    for team in teams:
        submission = current.get(team.id)
        status = submission.proposal_status if submission is not None else None
        if submission is None:
            excluded.append(_excluded(team, EXCLUDED_NO_SUBMISSION, "The team has not submitted anything."))
        elif status == ProcessingStatus.READY.value and submission.proposal_text:
            ready.append(submission.id)
        elif status == ProcessingStatus.PROCESSING.value:
            processing.append(team)
        elif status == ProcessingStatus.FAILED.value:
            reason = (submission.proposal_error or "the file could not be read").rstrip(". ")
            excluded.append(_excluded(team, EXCLUDED_PROPOSAL_FAILED, f"The proposal could not be processed: {reason}."))
        else:
            excluded.append(_excluded(team, EXCLUDED_NO_PROPOSAL, "The current submission has no proposal document."))
    if processing and purpose == RunPurpose.OFFICIAL:
        codes = ", ".join(team.code for team in processing)
        raise Conflict(
            f"The proposals of {codes} are still being processed. Wait a minute until they are ready (or have "
            "failed), then start the run again, so that every team is judged.",
            code="PROPOSALS_PROCESSING",
            details={"teams": [{"team_id": str(t.id), "team_code": t.code, "team_name": t.name} for t in processing]},
        )
    excluded += [
        _excluded(team, EXCLUDED_PROPOSAL_PROCESSING, "The proposal was still being processed when the run started.")
        for team in processing
    ]
    return ready, excluded


async def study_sources(session: AsyncSession, campaign: Campaign) -> list[uuid.UUID]:
    """The submissions an evaluation study run would judge now (processed current proposals)."""
    ready, _ = await _team_sources(session, campaign, RunPurpose.CONSISTENCY.value)
    return ready


async def _source_ids(
    session: AsyncSession, campaign: Campaign, probe_variant_ids: Sequence[uuid.UUID] | None, purpose: str
) -> tuple[list[uuid.UUID], str, list[dict[str, Any]]]:
    """(ids of what is judged, their kind, excluded teams)."""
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
        return list(found), "probe_variants", []
    ready, excluded = await _team_sources(session, campaign, purpose)
    return ready, "submissions", excluded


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
    avoid_orders: Sequence[Sequence[str]] = (),
    study: dict[str, Any] | None = None,
    created_by: uuid.UUID | None,
    ip: str | None = None,
) -> JudgeRun:
    """Create a judging run and queue its job. Everything that decides the result is
    recorded on the run (NFR13): model, prompt version, temperature requested and applied,
    embedding model, retrieval parameters, rubric version and the random seed.

    `avoid_orders` (evaluation studies) makes the run draw a submission order the study's
    other runs have not used; `study` is stored with the run (preset, baseline run)."""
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
    sources, source_kind, excluded = await _source_ids(session, campaign, probe_variant_ids, str(purpose))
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
    seed = counterbalanced_seed(sources, avoid_orders)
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
        # judge_runs has no rubric column: the rubric version is part of the reproducibility
        # record, as are the answer budget, the wider second look and the excluded teams.
        retrieval_params={
            "mode": settings.retrieval_mode,
            "top_k": settings.retrieval_top_k,
            "wide_top_k": settings.judge_wide_top_k,
            "rrf_k": settings.rrf_k,
            "candidates_per_retriever": CANDIDATES_PER_RETRIEVER,
            "query_instruction": embeddings.query_instruction_policy(),
            "chunk_tokens": settings.proposal_chunk_tokens,
            "chunk_overlap": settings.proposal_chunk_overlap,
            "max_attempts": settings.judge_max_attempts,
            "max_tokens": settings.ai_judge_max_tokens,
            "fallback_model": spec.fallback_model,
            "pacing": {"rpm": spec.rpm, "tpm": spec.tpm, "concurrency": spec.concurrency},
            "rubric_id": str(rubric.id),
            "rubric_version": rubric.version_no,
            "sources": source_kind,
            "excluded_teams": excluded,
            **({"study": study} if study else {}),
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
            "excluded_teams": [{"team": t["team_code"], "reason": t["reason"]} for t in excluded],
        },
        ip=ip,
    )
    await _publish_progress(session, run, "Queued: scoring starts in a moment.")
    return run


async def start_official_run(s: Scope, campaign_id: uuid.UUID) -> JudgeRunOut:
    """POST /campaigns/{id}/judging/runs: the lecturer starts (or re-runs) the official Judge."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    run = await start_run(s.session, s.ctx, campaign, temperature=OFFICIAL_TEMPERATURE, created_by=s.user.id, ip=s.ip)
    return run_out(run)


# =============================================================================
# Run views and controls
# =============================================================================
def _excluded_teams(run: JudgeRun) -> list[ExcludedTeam]:
    out = []
    for item in (run.retrieval_params or {}).get("excluded_teams") or []:
        if isinstance(item, dict) and item.get("team_id"):
            out.append(
                ExcludedTeam(
                    team_id=uuid.UUID(str(item["team_id"])),
                    team_code=str(item.get("team_code") or ""),
                    team_name=str(item.get("team_name") or ""),
                    reason=str(item.get("reason") or ""),
                    message=str(item.get("message") or ""),
                )
            )
    return out


def _models_used(run: JudgeRun) -> list[str]:
    """The models that actually answered (NFR13): set when the run completes, from the
    stored score rows; a fallback model shows up here even though model_name is the primary."""
    used = (run.retrieval_params or {}).get("models_used") or {}
    if isinstance(used, dict):
        return [str(name) for name, _ in sorted(used.items(), key=lambda item: (-int(item[1] or 0), str(item[0])))]
    return []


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
        excluded_teams=_excluded_teams(run),
        models_used=_models_used(run),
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


async def cancel_active_run(
    session: AsyncSession,
    ctx: SecurityContext,
    run: JudgeRun,
    campaign: Campaign,
    *,
    message: str = "Cancelled by the lecturer. Scores already stored are kept for reference only.",
    ip: str | None = None,
) -> None:
    """Cancel one active run (the caller holds its row lock). A task already talking to the
    model finishes and is stored, then the worker sees the cancelled status and stops."""
    previous = run.status
    run.status = RunStatus.CANCELLED.value
    run.finished_at = datetime.now(UTC)
    run.status_message = message
    await cancel_jobs(session, kind=JobKind.JUDGE_RUN, payload_key="run_id", payload_value=str(run.id))
    await session.flush()
    await audit.record(
        session, ctx, "judge.run_cancelled", owner_lecturer_id=campaign.owner_lecturer_id, campaign_id=campaign.id,
        entity_type="judge_run", entity_id=run.id, payload={"from": previous, "completed_tasks": run.completed_tasks}, ip=ip,
    )
    await _publish_progress(session, run, run.status_message)


async def cancel_run(s: Scope, run_id: uuid.UUID) -> JudgeRunOut:
    """Stop a run; it never produces award proposals."""
    run, campaign = await _lecturer_run(s, run_id, lock=True)
    if run.status not in RUN_ACTIVE_STATES:
        raise InvalidState("Only a queued, running or waiting run can be cancelled.", code="RUN_NOT_ACTIVE")
    await cancel_active_run(s.session, s.ctx, run, campaign, ip=s.ip)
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
        # Informational (FR22): teams whose rubric score counts as 0 because the run has no
        # score for them. Deliberately NOT a publish problem.
        unscored_teams=await awards.unscored_teams(s.session, rows),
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
    wide_top_k: int            # excerpts for the second look after "no evidence"
    max_tokens: int            # the answer budget sent with every call (free-tier safety)
    rubric_text: str
    criteria: list[_Criterion]
    tasks: list[_Task]
    purpose: str = RunPurpose.OFFICIAL.value
    job_id: uuid.UUID | None = None
    worker_id: str | None = None  # the job's lock owner: every write checks it (fencing)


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


# Why scoring stops early, other than a provider error.
HALT_CANCELLED = "cancelled"   # the run is no longer active (the lecturer cancelled it)
HALT_STALE = "stale"           # investing was reopened, or the campaign left locked/review
HALT_LOCK_LOST = "lock_lost"   # another worker owns the job now (app.worker.runner)

_STOPPED_MESSAGE = (
    "Stopped because the campaign is no longer locked or in review (for example, investing was reopened). "
    "Start a new run once submissions are locked again."
)
_OUT_OF_DATE_MESSAGE = (
    "Stopped because investing was reopened after this run started, so its scores would be out of date. "
    "Start a new run."
)
# What the prompt adds around the excerpts: rules, rubric text and instructions (approx. tokens).
PROMPT_OVERHEAD_TOKENS = 1200


class _LockLost(Exception):
    """This worker no longer holds the job's lock: stop without writing anything."""


@dataclass
class _Stop:
    event: asyncio.Event = field(default_factory=asyncio.Event)
    unavailable: ProviderUnavailable | None = None
    config_error: ProviderConfigError | None = None
    crash: BaseException | None = None
    halt: str | None = None
    stored: int = 0  # tasks stored by this execution: progress resets the wait back-off

    def halt_with(self, reason: str) -> None:
        self.halt = self.halt or reason
        self.event.set()


def _spec_for(run: JudgeRun) -> ModelSpec:
    """The model the run was started with. A run never switches model half-way (NFR13),
    even if the AI settings change while it waits for the provider; its pacing is the one
    recorded at the start."""
    current = get_ai_config().judge
    if (current.provider, current.model) == (run.provider, run.model_name):
        return current
    pacing = (run.retrieval_params or {}).get("pacing") or {}
    return ModelSpec(
        "judge", run.provider, run.model_name, effort=run.effort,
        concurrency=int(pacing.get("concurrency") or current.concurrency),
        rpm=int(pacing.get("rpm") or 0), tpm=int(pacing.get("tpm") or 0),
    )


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
        if campaign is None or campaign.status not in JUDGE_STATES or run.is_stale:
            # Never pay for scores nobody can use (task check, SPEC 4.9).
            run.status = RunStatus.CANCELLED.value
            run.finished_at = datetime.now(UTC)
            relocked = run.is_stale and campaign is not None and campaign.status in JUDGE_STATES
            run.status_message = _OUT_OF_DATE_MESSAGE if relocked else _STOPPED_MESSAGE
            await _publish_progress(session, run, run.status_message)
            return JobOutcome.done(run.status_message)
        rubric_text, criteria = await _load_criteria(session, run)
        sources = await _load_sources(session, run)
        # Vectors the API left to the worker (evaluation variants) are made now, so retrieval
        # never depends on whether the embed_chunks job has run yet.
        await embed_missing_chunks(session, [source.id for source in sources])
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
        params = run.retrieval_params or {}
        return _Plan(
            run_id=run.id,
            purpose=run.purpose,
            campaign_id=run.campaign_id,
            owner_id=run.owner_lecturer_id,
            ctx=ctx,
            spec=_spec_for(run),
            seed=run.random_seed,
            temperature=float(run.temperature) if (run.temperature is not None and run.temperature_applied) else None,
            effort=run.effort,
            mode=str(params.get("mode") or settings.retrieval_mode),
            top_k=int(params.get("top_k") or settings.retrieval_top_k),
            wide_top_k=int(params.get("wide_top_k") or settings.judge_wide_top_k),
            max_tokens=int(params.get("max_tokens") or settings.ai_judge_max_tokens),
            rubric_text=rubric_text,
            criteria=criteria,
            tasks=tasks,
            job_id=job.id,
            worker_id=job.locked_by,
        )


# =============================================================================
# Cheap checks: is the work still wanted, and is the job still ours? (tasks 4 and 5)
# =============================================================================
async def _job_owned(session: AsyncSession, job_id: uuid.UUID | None, worker_id: str | None, *, lock: bool) -> bool:
    """Does `worker_id` still hold the job? With lock=True the job row is locked for the
    rest of the caller's transaction (fencing): a stale-lock takeover then waits for this
    transaction, and a write made after a takeover is refused here instead of clashing."""
    if job_id is None or not worker_id:
        return True  # not run by the queue (nothing to fence)
    sql = "SELECT locked_by FROM jobs WHERE id = :id AND status = 'running'" + (" FOR UPDATE" if lock else "")
    owner = (await session.execute(text(sql), {"id": job_id})).scalar_one_or_none()
    return owner == worker_id


async def _require_lock(session: AsyncSession, plan: _Plan) -> None:
    if not await _job_owned(session, plan.job_id, plan.worker_id, lock=True):
        raise _LockLost()


async def _halt_reason(plan: _Plan) -> str | None:
    """Checked before every task, so a run stops paying for model calls as soon as nobody
    wants its scores: the lecturer cancelled it, investing was reopened (stale), the
    campaign left locked/review, or another worker took the job over. One small query."""
    async with tenant_session(plan.ctx) as session:
        row = (
            await session.execute(
                text(
                    "SELECT r.status, r.is_stale, c.status AS campaign_status FROM judge_runs r "
                    "JOIN campaigns c ON c.id = r.campaign_id WHERE r.id = :run"
                ),
                {"run": plan.run_id},
            )
        ).first()
        owned = await _job_owned(session, plan.job_id, plan.worker_id, lock=False)
    if not owned:
        return HALT_LOCK_LOST
    if row is None or row.status not in RUN_ACTIVE_STATES:
        return HALT_CANCELLED
    if row.is_stale or row.campaign_status not in JUDGE_STATES:
        return HALT_STALE
    return None


# =============================================================================
# One task: retrieve -> ask -> gate -> retry (FR22-FR24)
# =============================================================================
async def _retrieve(plan: _Plan, task: _Task, embedding: list[float] | None, top_k: int) -> list[RetrievedChunk]:
    async with tenant_session(plan.ctx) as session:  # closed before any model call
        return await retrieve(
            session,
            campaign_id=plan.campaign_id,
            source_type=SourceType.PROPOSAL.value,
            query=task.criterion.query,
            source_ids=[task.source.id],  # only THIS proposal: never another team's text
            top_k=top_k,
            mode=plan.mode,
            query_embedding=embedding,
        )


def _fit_token_budget(plan: _Plan, chunks: Sequence[RetrievedChunk], keep: int) -> list[RetrievedChunk]:
    """Drop the lowest-ranked excerpts that would push one request over the role's
    tokens-per-minute budget (a free tier refuses such a request outright). The first
    `keep` excerpts - those of the normal look - always stay."""
    if not plan.spec.tpm:
        return list(chunks)
    budget = int(plan.spec.tpm * 0.9) - plan.max_tokens - PROMPT_OVERHEAD_TOKENS
    kept: list[RetrievedChunk] = []
    used = 0
    for index, chunk in enumerate(chunks):
        cost = approx_tokens(chunk.text)
        if index >= keep and used + cost > budget:
            break
        kept.append(chunk)
        used += cost
    return kept


async def _wider_excerpts(
    plan: _Plan, task: _Task, embedding: list[float] | None, current: Sequence[RetrievedChunk]
) -> list[RetrievedChunk]:
    """The excerpts for the second look after "no evidence": the top settings.judge_wide_top_k
    chunks of the proposal (the whole proposal when it has no more chunks than that), within
    the token budget. Empty when that would show nothing new."""
    if plan.wide_top_k <= len(current):
        return []
    wide = _fit_token_budget(plan, await _retrieve(plan, task, embedding, plan.wide_top_k), keep=len(current))
    return wide if len(wide) > len(current) else []


async def _ask(
    plan: _Plan,
    client: LLMClient | None,
    task: _Task,
    chunks: Sequence[RetrievedChunk],
    attempt: int,
    previous: str | None,
    outcome: _Outcome,
    *,
    widened: bool = False,
) -> JudgeOutput:
    """One answer from the model (or the offline judge). Raises ProviderOutputError when
    the answer is not valid JudgeOutput JSON, ProviderUnavailable when the model is down."""
    started = time.perf_counter()
    try:
        if client is None:
            excerpts = [(str(c.id), c.text, c.char_start, c.char_end) for c in chunks]
            output = offline_judge(
                task.criterion.context, excerpts, task.source.text, seed=plan.seed, temperature=plan.temperature,
                source_id=task.source.id,
            )
            outcome.raw = output.model_dump()
            return output
        prompt = judge_prompt(
            task.criterion.context, [(str(c.id), c.text) for c in chunks], attempt=attempt, previous_failure=previous,
            widened=widened,
        )
        response = await client.generate_json(
            system=prompt.system,
            user=prompt.user,
            schema=schema_for(JUDGE_SCORE),
            schema_name=JUDGE_SCORE,
            # Free tiers count the REQUESTED maximum against their tokens per minute (Groq: 8,000).
            max_tokens=plan.max_tokens,
            temperature=plan.temperature,
            effort=plan.effort,
        )
        outcome.input_tokens += response.input_tokens or 0
        outcome.output_tokens += response.output_tokens or 0
        # The model that actually answered (a fallback model may have taken over, NFR13).
        outcome.raw = {
            "data": response.data, "model": response.model, "provider": response.provider,
            "request_id": response.request_id, "max_tokens": response.applied.get("max_tokens"),
        }
        return parse_output(JudgeOutput, response.data)
    finally:
        outcome.latency_ms += int((time.perf_counter() - started) * 1000)


async def _judge_task(plan: _Plan, client: LLMClient | None, task: _Task, embedding: list[float] | None) -> _Outcome:
    """Score one (submission, criterion) pair with the evidence gate and retries (FR23, FR24).

    "No evidence" in the top-k excerpts gets ONE more look with the wider excerpts (if an
    attempt is left and they show more of the proposal); no evidence there either goes to
    the lecturer. The failure log records the widening ("action": "widened_retrieval")."""
    chunks = await _retrieve(plan, task, embedding, plan.top_k)
    outcome = _Outcome(chunk_ids=[str(c.id) for c in chunks])
    previous: str | None = None
    widened = look_again = False
    for attempt in range(1, settings.judge_max_attempts + 1):
        outcome.attempts = attempt
        try:
            output = await _ask(plan, client, task, chunks, attempt, previous, outcome, widened=look_again)
        except ProviderOutputError as exc:
            # Answered, but not in the required shape: retry with the problem spelled out.
            outcome.failure_log.append(
                {"attempt": attempt, "reason": "invalid_output", "message": _short(exc, 600), "problems": ["invalid_output"]}
            )
            previous, look_again = str(exc), False
            continue
        result = check_judge_output(
            output,
            rubric_canonical_text=plan.rubric_text,
            criterion_span=task.criterion.span,
            proposal_text=task.source.text,
            max_score=task.criterion.max_score,
            criterion_descriptor=task.criterion.context.descriptor,
            retrieved_spans=[(c.char_start, c.char_end) for c in chunks],
            neutralised_spans=task.source.neutralised,
            levels=task.criterion.context.levels,
        )
        if result.ok:
            outcome.result = result
            return outcome
        entry = result.as_failure(attempt)
        look_again = False
        if result.reason == NO_EVIDENCE:
            wide = [] if widened or attempt >= settings.judge_max_attempts else await _wider_excerpts(plan, task, embedding, chunks)
            if wide:
                entry.update(action="widened_retrieval", excerpts=len(wide))
                outcome.failure_log.append(entry)
                chunks, widened, look_again, previous = wide, True, True, None
                outcome.chunk_ids = [str(c.id) for c in chunks]
                continue
            outcome.failure_log.append(entry)
            break  # SPEC 4.9: still no evidence - the lecturer marks it, no further retry
        outcome.failure_log.append(entry)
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


def _already_stored(exc: IntegrityError) -> bool:
    return "uq_judge_scores_task" in str(exc)


async def _add_row(session: AsyncSession, row: JudgeScore) -> bool:
    """Insert one score row in a savepoint. False when the task already has a row for this
    run (unique index uq_judge_scores_task) - stored meanwhile by a worker that took over."""
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError as exc:
        if row in session:
            session.expunge(row)
        if _already_stored(exc):
            return False
        raise
    return True


async def _insert_score(session: AsyncSession, plan: _Plan, task: _Task, outcome: _Outcome) -> JudgeScore | None:
    if outcome.result is not None:
        row = _score_row(plan, task, outcome)
        try:
            return row if await _add_row(session, row) else None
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
    return row if await _add_row(session, row) else None


async def _store(plan: _Plan, task: _Task, outcome: _Outcome) -> bool:
    """Write one task's score and advance the run's counters in one short transaction.

    Fenced (task 4): the transaction first locks the job row and checks this worker still
    owns it, else raises _LockLost. Returns False when the task was already stored."""
    async with tenant_session(plan.ctx) as session:
        await _require_lock(session, plan)
        score = await _insert_score(session, plan, task, outcome)
        if score is None:
            return False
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
        # Only an official run asks the lecturer to mark a criterion by hand; an escalation in
        # an evaluation run is a measurement, which the lab reports itself.
        if not verified and plan.purpose == RunPurpose.OFFICIAL:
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
                    "reason": last.get("message") or last.get("reason"),
                    "reason_code": last.get("reason"),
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
    return True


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
                halt = await _halt_reason(plan)  # before paying for a model call
                if halt:
                    stop.halt_with(halt)
                    return
                outcome = await _judge_task(plan, client, task, vectors.get(task.criterion.id))
                if await _store(plan, task, outcome):
                    stop.stored += 1
            except _LockLost:
                stop.halt_with(HALT_LOCK_LOST)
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


async def _finish_run(plan: _Plan, status: str, message: str, *, error: str | None = None) -> bool:
    """Close or pause the run. Fenced like every write: nothing happens (False) when
    another worker has taken the job over."""
    async with tenant_session(plan.ctx) as session:
        if not await _job_owned(session, plan.job_id, plan.worker_id, lock=True):
            return False
        run = await session.get(JudgeRun, plan.run_id, with_for_update=True)
        if run is None or run.status not in RUN_ACTIVE_STATES:
            return True
        run.status = status
        run.status_message = message
        run.error = error
        if status in (RunStatus.FAILED, RunStatus.CANCELLED):
            run.finished_at = datetime.now(UTC)
        await _publish_progress(session, run, message)
    return True


def _in_about(seconds: float) -> str:
    return f"about {max(1, round(seconds))} seconds" if seconds < 90 else f"about {max(1, round(seconds / 60))} min"


async def _wait_for_model(plan: _Plan, job: JobInfo, exc: ProviderUnavailable, *, progressed: bool) -> JobOutcome:
    """NFR14: keep everything scored so far and try again later, never fail the campaign -
    but never wait for ever either.

    * The delay is what the provider asked for (Retry-After ...), else a back-off that
      grows with each wait and starts again once the run made progress.
    * A wait is not a failed attempt (app.worker.queue). After settings.ai_wait_budget_hours
      of waiting without progress the run is FAILED with a clear message; Retry starts a
      fresh budget."""
    now = datetime.now(UTC)
    progress = wait_progress(job.progress, progressed=progressed, now=now)
    if now - (waiting_since(progress) or now) >= wait_budget():
        hours = settings.ai_wait_budget_hours
        message = (
            f"The AI provider has not been available for {hours:g} hours ({_short(exc)}), so the run stopped. "
            "Scores already stored are kept: press Retry to continue from them."
        )
        await _finish_run(plan, RunStatus.FAILED.value, message, error=message)
        return JobOutcome.fail(message)
    delay = wait_delay(exc.retry_after, int(progress[WAITS]) - 1)
    message = (
        f"The AI provider is not available right now ({_short(exc)}). Scores already stored are kept and "
        f"PitchFund retries automatically in {_in_about(delay)}. You can also press Retry now."
    )
    await _finish_run(plan, RunStatus.WAITING_FOR_MODEL.value, message)
    return JobOutcome.wait(delay, message, progress=progress)


async def _fail_run(plan: _Plan, exc: ProviderConfigError) -> JobOutcome:
    """Waiting cannot fix a wrong key or model name: fail with an actionable message."""
    message = (
        f"The AI Judge could not use the model: {_short(exc)}. Check the Judge provider settings "
        "(API key and model name), then press Retry."
    )
    await _finish_run(plan, RunStatus.FAILED.value, message, error=message)
    return JobOutcome.fail(message)


async def _models_used_counts(session: AsyncSession, run: JudgeRun) -> dict[str, int]:
    """How many scores each model answered (NFR13), from the stored raw responses."""
    rows = await session.execute(
        text(
            "SELECT raw_response ->> 'model' AS model, count(*) AS n FROM judge_scores "
            "WHERE run_id = :id GROUP BY 1"
        ),
        {"id": run.id},
    )
    used: dict[str, int] = {}
    for row in rows.all():
        name = row.model or run.model_name  # the offline judge stores no model name
        used[name] = used.get(name, 0) + int(row.n)
    return used


async def _complete(plan: _Plan) -> JobOutcome:
    """All tasks stored: reconcile the counters from the rows, close the run and (for an
    official run) propose awards from it."""
    async with tenant_session(plan.ctx) as session:
        if not await _job_owned(session, plan.job_id, plan.worker_id, lock=True):
            return JobOutcome.done("Another worker took this run over.")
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
        # NFR13: record the model(s) that actually answered next to the configured one.
        run.retrieval_params = {**(run.retrieval_params or {}), "models_used": await _models_used_counts(session, run)}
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
        client = get_client(plan.spec)  # the BACKGROUND client: longer timeout, normal SDK retries
    except ProviderConfigError as exc:
        return await _fail_run(plan, exc)
    stop = await _run_tasks(plan, client)
    if stop.halt == HALT_LOCK_LOST:
        # Another worker continues the run; this one writes nothing more (the runner's
        # fenced outcome write finds 0 rows as well).
        return JobOutcome.done("Another worker took this run over.")
    if stop.halt == HALT_STALE:
        reason = await _stale_message(plan)
        await _finish_run(plan, RunStatus.CANCELLED.value, reason)
        return JobOutcome.done(reason)
    if stop.halt == HALT_CANCELLED:
        return JobOutcome.done("The run was cancelled.")
    if stop.config_error is not None:
        return await _fail_run(plan, stop.config_error)
    if stop.unavailable is not None:
        return await _wait_for_model(plan, job, stop.unavailable, progressed=stop.stored > 0)
    if stop.crash is not None:
        raise stop.crash
    return await _complete(plan)


async def _stale_message(plan: _Plan) -> str:
    async with tenant_session(plan.ctx) as session:
        campaign = await session.get(Campaign, plan.campaign_id)
    return _OUT_OF_DATE_MESSAGE if campaign is not None and campaign.status in JUDGE_STATES else _STOPPED_MESSAGE


async def execute_run(job: JobInfo) -> JobOutcome:
    """Entry point of the JUDGE_RUN job handler. An unexpected error is re-raised so the
    queue retries the job (scored tasks are kept); the run shows what happened. The
    runner stores the outcome (fenced by the job's lock owner)."""
    try:
        return await _execute(job)
    except Exception as exc:
        await _note_crash(job, exc)
        raise


async def _note_crash(job: JobInfo, exc: BaseException) -> None:
    try:
        async with tenant_session(job.system_context()) as session:
            if not await _job_owned(session, job.id, job.locked_by, lock=True):
                return  # another worker owns the run now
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


async def fail_run_of_job(job: JobInfo, message: str) -> None:
    """Failure hook of JUDGE_RUN jobs (app.worker.handlers): when the job has failed for
    good - every attempt crashed, the wait budget ran out, no handler - the run must not
    stay queued, scoring or "waiting for the AI provider", where it would block new runs
    and publishing for ever. Retry still continues from the criteria already scored."""
    run_id = job.payload.get("run_id")
    if not run_id:
        return
    async with tenant_session(job.system_context()) as session:
        run = await session.get(JudgeRun, uuid.UUID(str(run_id)), with_for_update=True)
        if run is None or run.status not in RUN_ACTIVE_STATES:
            return
        run.status = RunStatus.FAILED.value
        run.finished_at = datetime.now(UTC)
        run.error = _short(message, 600)
        run.status_message = "The run stopped. Press Retry to continue from the criteria already scored."


__all__ = [
    "OFFICIAL_TEMPERATURE",
    "STATUS_LABELS",
    "cancel_active_run",
    "cancel_run",
    "counterbalanced_seed",
    "criterion_order",
    "execute_run",
    "fail_run_of_job",
    "get_run",
    "overview",
    "retry_run",
    "run_out",
    "start_official_run",
    "start_run",
    "study_sources",
    "submission_order",
    "trust_checks",
]
