"""The evaluation lab: can the AI Judge be trusted? (IR 3.8; NFR4, NFR13)

The lab runs three checks and shows each one as a card on one dashboard:

1. Consistency (NFR4). Every proposal is judged again: twice in total with the Quick
   preset, three times with Standard. The latest official run counts as the first
   judgement when it judged the same proposals with the same model and rubric, so Quick
   needs only one new run. PASS: no score moves by more than one rubric band.
2. Evidence (FR23, FR24). In the latest official run, how many scores came with a rubric
   quotation and a proposal quotation that the evidence gate found word for word? A task
   without valid evidence is not scored but escalated to the lecturer.
   PASS: at least 90% of the scoring tasks are verified.
3. Agreement. The lecturer marks the proposals blind (no AI score, quotation or team name
   is shown), and the lab compares those marks with the AI's verified scores on the rubric
   bands (weighted kappa). PASS: kappa of at least 0.61, "substantial" agreement in Landis
   and Koch's (1977) words.

The evaluation runs are ordinary judging runs (services.judge.start_run) grouped by
`judge_runs.study_id`. They are queued for the worker, scored, gated and recorded exactly
like the official run (NFR13). The lecturer can stop a running evaluation; finished runs
are kept and counted.
"""

from __future__ import annotations

import csv
import io
import json
import math
import random
import re
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import get_ai_config
from app.ai.prompts import JUDGE_PROMPT_VERSION
from app.core import audit
from app.core.context import Scope
from app.core.errors import AppError, Conflict, InvalidState
from app.db.enums import CampaignStatus, ProcessingStatus, RunPurpose, RunStatus, ScoreStatus
from app.db.models import Campaign, JudgeRun, JudgeScore, LecturerMark, RubricCriterion, Submission, Team
from app.evaluation import stats
from app.rag.ingest import advisory_lock
from app.schemas.evaluation import (
    AgreementCheck,
    BlindCriterion,
    BlindMark,
    BlindMarking,
    BlindSubmission,
    ConsistencyCheck,
    CriterionAgreement,
    CriterionConsistency,
    EvaluationRunRequest,
    EvaluationSummary,
    EvidenceCheck,
    MarksRequest,
    MarksSaved,
    PresetKey,
    PresetOption,
    Progress,
    StudyStarted,
    StudyStopped,
)
from app.services import awards, judge, scoring
from app.services.access import JUDGE_STATES, load_campaign, require_lecturer, require_status
from app.services.awards import RUN_ACTIVE_STATES
from app.services.rubric import confirmed_rubric

# When each action is allowed. The evaluation runs the Judge, so it starts when the Judge
# may run (locked / in review); results stay readable afterwards, and an archived campaign
# is read-only (SPEC 2.2).
VIEW_STATES = (CampaignStatus.LOCKED, CampaignStatus.REVIEW, CampaignStatus.PUBLISHED, CampaignStatus.ARCHIVED)
MARK_STATES = (CampaignStatus.LOCKED, CampaignStatus.REVIEW, CampaignStatus.PUBLISHED)
RUN_STATES = JUDGE_STATES

# The pass marks of the three checks.
EVIDENCE_PASS_SHARE = 0.90   # at least 90% of the official run's scores verified
AGREEMENT_PASS_KAPPA = 0.61  # "substantial" agreement or better (Landis & Koch 1977)
MIN_AGREEMENT_ITEMS = 4      # marked cells needed before agreement is judged at all

DEFAULT_BANDS = 5            # one band = max_score / 5 when the rubric lists no levels (NFR4)
SECONDS_PER_CALL_GUESS = 60.0  # a free AI plan's pace, used until this model has been timed here
MARGIN_MINUTES = (5, 10)     # added to every time estimate, so the lab never under-promises
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True)
class Preset:
    key: PresetKey
    label: str
    judgements: int  # how many times every proposal is judged, the official run included
    description: str


PRESETS: dict[PresetKey, Preset] = {
    "quick": Preset("quick", "Quick", 2, "Every proposal is judged twice: the fastest way to see whether scores hold steady."),
    "standard": Preset("standard", "Standard", 3, "Every proposal is judged three times: a firmer result for a report."),
}


# =============================================================================
# Small helpers
# =============================================================================
async def _campaign(s: Scope, campaign_id: uuid.UUID, states: Sequence[str], action: str) -> Campaign:
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, tuple(states), action)
    return campaign


def _invalid(message: str, field: str) -> AppError:
    return AppError(message, code="VALIDATION_ERROR", field=field, status_code=422)


def _band_count(criterion: RubricCriterion) -> int:
    return len(criterion.levels) if criterion.levels else DEFAULT_BANDS


def _band_width(criterion: RubricCriterion) -> float:
    """One rubric band in points: max_score / number of levels (NFR4)."""
    return float(criterion.max_score) / _band_count(criterion)


def _band_index(score: float, criterion: RubricCriterion) -> int:
    """The rubric band a score falls in (0 = lowest). Uses the levels' minimum scores when
    every level has one, otherwise equal-width bands."""
    mins = [level.get("min") for level in criterion.levels or []]
    if mins and all(isinstance(m, int | float) for m in mins):
        return max(0, sum(1 for m in sorted(mins) if score + 1e-9 >= float(m)) - 1)
    return min(_band_count(criterion) - 1, int(score / _band_width(criterion) + 1e-9))


def _verified(row: Any) -> float | None:
    """The AI's own score for a task. Only a verified score counts: an escalated task has
    no score (FR24), and lecturer overrides are human decisions, so they are left out."""
    return float(row.score) if row.status == ScoreStatus.VERIFIED and row.score is not None else None


def _weighted_percent(scores: dict[uuid.UUID, float], criteria: Sequence[RubricCriterion]) -> float | None:
    """A proposal's weighted total (0-100) over the criteria that have a score."""
    parts = [(float(c.weight), scores[c.id] / float(c.max_score)) for c in criteria if c.id in scores]
    if not parts:
        return None
    total = sum(w for w, _ in parts)
    share = sum(w * f for w, f in parts) / total if total > 0 else sum(f for _, f in parts) / len(parts)
    return scoring.round_half_up(share * 100, 2)


# =============================================================================
# Loading the lab's data once per request
# =============================================================================
@dataclass
class _Lab:
    campaign: Campaign
    runs: list[JudgeRun]                    # every judging run of the campaign, oldest first
    scores: dict[uuid.UUID, list[Any]]      # run id -> its score rows (light columns only)
    criteria: dict[uuid.UUID, RubricCriterion]
    official: JudgeRun | None               # the latest completed official run

    def run_criteria(self, run: JudgeRun) -> list[RubricCriterion]:
        """The criteria of the rubric version the run recorded (NFR13)."""
        rubric_id = str((run.retrieval_params or {}).get("rubric_id") or "")
        return sorted((c for c in self.criteria.values() if str(c.rubric_id) == rubric_id), key=lambda c: c.position)

    def latest_study(self) -> list[JudgeRun]:
        """The runs of the newest evaluation, plus the official run it counted as its
        first judgement (recorded as `baseline_run_id` when the evaluation started)."""
        studies: dict[uuid.UUID, list[JudgeRun]] = {}
        for run in self.runs:
            if run.purpose == RunPurpose.CONSISTENCY and run.study_id is not None:
                studies.setdefault(run.study_id, []).append(run)
        if not studies:
            return []
        newest = max(studies.values(), key=lambda runs: runs[0].created_at)
        baseline_id = str(_study_meta(newest).get("baseline_run_id") or "")
        baseline = [run for run in self.runs if str(run.id) == baseline_id]
        return baseline + newest

    def active(self) -> list[JudgeRun]:
        return [r for r in self.runs if r.purpose != RunPurpose.OFFICIAL and r.status in RUN_ACTIVE_STATES]


def _study_meta(runs: Sequence[JudgeRun]) -> dict[str, Any]:
    """What start_evaluation stored with the runs (preset, baseline run)."""
    for run in runs:
        meta = (run.retrieval_params or {}).get("study")
        if meta:
            return dict(meta)
    return {}


async def _official_run(session: AsyncSession, campaign_id: uuid.UUID) -> JudgeRun | None:
    return (
        await session.execute(
            select(JudgeRun)
            .where(
                JudgeRun.campaign_id == campaign_id,
                JudgeRun.purpose == RunPurpose.OFFICIAL.value,
                JudgeRun.status == RunStatus.COMPLETED.value,
            )
            .order_by(JudgeRun.finished_at.desc().nulls_last(), JudgeRun.created_at.desc())
            .limit(1)
        )
    ).scalars().first()


async def _load_lab(session: AsyncSession, campaign: Campaign) -> _Lab:
    runs = (
        await session.execute(
            select(JudgeRun).where(JudgeRun.campaign_id == campaign.id).order_by(JudgeRun.created_at, JudgeRun.id)
        )
    ).scalars().all()
    scores: dict[uuid.UUID, list[Any]] = defaultdict(list)
    columns = (
        JudgeScore.run_id, JudgeScore.submission_id, JudgeScore.criterion_id, JudgeScore.team_id,
        JudgeScore.status, JudgeScore.score, JudgeScore.max_score, JudgeScore.attempts,
    )
    for row in (await session.execute(select(*columns).where(JudgeScore.campaign_id == campaign.id))).all():
        scores[row.run_id].append(row)
    criteria = (
        await session.execute(select(RubricCriterion).where(RubricCriterion.campaign_id == campaign.id))
    ).scalars().all()
    return _Lab(campaign, list(runs), scores, {c.id: c for c in criteria}, await _official_run(session, campaign.id))


# =============================================================================
# Check 1: consistency (NFR4)
# =============================================================================
def _consistency(lab: _Lab) -> ConsistencyCheck:
    runs = lab.latest_study()
    if not runs:
        return ConsistencyCheck(
            status="not_run", measured_at=None, preset=None, judgements=0, items=0, within_band=0, criteria=[],
            note="Not measured yet. Run the evaluation to judge every proposal again.",
        )
    done = [run for run in runs if run.status == RunStatus.COMPLETED]
    running = any(run.status in RUN_ACTIVE_STATES for run in runs)
    meta = _study_meta(runs)
    # criterion -> submission -> the verified scores it got in the finished runs
    cells: dict[uuid.UUID, dict[uuid.UUID, list[float]]] = defaultdict(lambda: defaultdict(list))
    for run in done:
        for row in lab.scores.get(run.id, []):
            if (value := _verified(row)) is not None:
                cells[row.criterion_id][row.submission_id].append(value)
    criteria: list[CriterionConsistency] = []
    for criterion in lab.run_criteria(runs[-1]):
        repeated = [values for values in cells[criterion.id].values() if len(values) >= 2]
        band = _band_width(criterion)
        criteria.append(
            CriterionConsistency(
                code=criterion.code,
                title=criterion.title,
                band_width=round(band, 2),
                items=len(repeated),
                within_band=sum(1 for values in repeated if not stats.exceeds_one_band(values, band)),
                largest_change=round(max(max(v) - min(v) for v in repeated), 2) if repeated else None,
            )
        )
    items = sum(c.items for c in criteria)
    within = sum(c.within_band for c in criteria)
    note = None
    if running:
        status = "running"
        note = "The evaluation is still running. The result appears when every judgement has finished."
    elif items == 0:
        status = "not_run"
        note = "Fewer than two judgements of a proposal finished, so nothing could be compared. Run the evaluation again."
    else:
        status = "pass" if within == items else "fail"
        if status == "fail":
            moved = ", ".join(c.code for c in criteria if c.within_band < c.items)
            note = f"Some scores moved by more than one rubric band ({moved}). Check those criteria before relying on the AI's scores."
    return ConsistencyCheck(
        status=status,
        measured_at=max((run.finished_at for run in done if run.finished_at), default=None),
        preset=meta.get("preset"),
        judgements=len(done),
        items=items,
        within_band=within,
        criteria=criteria,
        note=note,
    )


# =============================================================================
# Check 2: evidence (FR23, FR24)
# =============================================================================
def _evidence(lab: _Lab) -> EvidenceCheck:
    run = lab.official
    if run is None:
        return EvidenceCheck(
            status="not_run", run_id=None, scores=0, verified=0, escalated=0, first_try=0, verified_share=None,
            note="Run the AI Judge first: this check reads its latest official run.",
        )
    rows = lab.scores.get(run.id, [])
    verified = sum(1 for r in rows if r.status == ScoreStatus.VERIFIED)
    escalated = sum(1 for r in rows if r.status == ScoreStatus.ESCALATED)
    share = round(verified / len(rows), 4) if rows else None
    notes = []
    if escalated:
        notes.append(f"{escalated} task(s) had no valid evidence, so the Judge did not score them and sent them to you instead.")
    if run.is_stale:
        notes.append("A proposal or the rubric changed after this run, so run the AI Judge again for an up-to-date result.")
    return EvidenceCheck(
        status=("pass" if share >= EVIDENCE_PASS_SHARE else "fail") if share is not None else "not_run",
        run_id=run.id,
        scores=len(rows),
        verified=verified,
        escalated=escalated,
        first_try=sum(1 for r in rows if r.status == ScoreStatus.VERIFIED and r.attempts == 1),
        verified_share=share,
        note=" ".join(notes) or None,
    )


# =============================================================================
# Check 3: agreement with the lecturer's blind marks
# =============================================================================
@dataclass(frozen=True)
class _Pair:
    submission_id: uuid.UUID
    criterion: RubricCriterion
    lecturer: float
    ai: float


async def _marks(session: AsyncSession, campaign: Campaign) -> list[Any]:
    rows = await session.execute(
        select(LecturerMark.submission_id, LecturerMark.criterion_id, LecturerMark.score, LecturerMark.note).where(
            LecturerMark.campaign_id == campaign.id, LecturerMark.marked_by == campaign.owner_lecturer_id
        )
    )
    return list(rows.all())


def _pairs(lab: _Lab, marks: Sequence[Any]) -> list[_Pair]:
    """Cells both the lecturer and the AI scored. An escalated AI task has no score and drops out."""
    if lab.official is None:
        return []
    ai = {(r.submission_id, r.criterion_id): _verified(r) for r in lab.scores.get(lab.official.id, [])}
    criteria = {c.id: c for c in lab.run_criteria(lab.official)}
    pairs = []
    for mark in marks:
        ai_score, criterion = ai.get((mark.submission_id, mark.criterion_id)), criteria.get(mark.criterion_id)
        if ai_score is not None and criterion is not None:
            pairs.append(_Pair(mark.submission_id, criterion, float(mark.score), ai_score))
    return pairs


def _kappa(pairs: Sequence[_Pair]) -> stats.StatResult:
    bands = max((_band_count(p.criterion) for p in pairs), default=DEFAULT_BANDS)
    return stats.weighted_kappa(
        [_band_index(p.lecturer, p.criterion) for p in pairs],
        [_band_index(p.ai, p.criterion) for p in pairs],
        categories=list(range(bands)),
    )


def _ranking(pairs: Sequence[_Pair]) -> stats.StatResult:
    """Do the lecturer and the AI put the proposals in the same order? Each total is taken
    over the criteria both of them scored, so a missing AI score does not distort it."""
    by_submission: dict[uuid.UUID, list[_Pair]] = defaultdict(list)
    for pair in pairs:
        by_submission[pair.submission_id].append(pair)
    lecturer, ai = [], []
    for items in by_submission.values():
        criteria = [p.criterion for p in items]
        lecturer.append(_weighted_percent({p.criterion.id: p.lecturer for p in items}, criteria))
        ai.append(_weighted_percent({p.criterion.id: p.ai for p in items}, criteria))
    return stats.spearman(lecturer, ai)


def _agreement(lab: _Lab, marks: Sequence[Any], total_items: int) -> AgreementCheck:
    pairs = _pairs(lab, marks)
    empty = {"kappa": None, "kappa_label": stats.landis_koch(None), "mean_difference": None, "ranking": None, "criteria": []}
    if lab.official is None:
        note = "Run the AI Judge first: this check compares your marks with its scores."
        return AgreementCheck(status="not_run", marked_items=len(marks), total_items=total_items, compared=0, note=note, **empty)
    if len(pairs) < MIN_AGREEMENT_ITEMS:
        note = (
            "Not measured yet. Mark the proposals yourself under Blind marking: no AI score is shown there, so your "
            f"marks stay independent. At least {MIN_AGREEMENT_ITEMS} marked scores are needed."
        )
        return AgreementCheck(status="not_run", marked_items=len(marks), total_items=total_items, compared=len(pairs), note=note, **empty)
    overall = _kappa(pairs)
    per_criterion = []
    for criterion in lab.run_criteria(lab.official):
        mine = [p for p in pairs if p.criterion.id == criterion.id]
        kappa = _kappa(mine)
        per_criterion.append(
            CriterionAgreement(
                code=criterion.code, title=criterion.title, pairs=len(mine),
                kappa=round(kappa.value, 3) if kappa.value is not None else None, label=stats.landis_koch(kappa.value),
            )
        )
    gap = sum(abs(p.lecturer - p.ai) / float(p.criterion.max_score) for p in pairs) / len(pairs) * 100
    ranking = _ranking(pairs)
    notes = []
    if overall.value is None:
        notes.append(overall.note or "Agreement cannot be computed from these marks.")
    elif ranking.value is None and ranking.note:
        notes.append(f"Same order: {ranking.note[0].lower()}{ranking.note[1:]}")
    if len(marks) > len(pairs):
        notes.append(f"{len(marks) - len(pairs)} marked score(s) have no verified AI score to compare with.")
    status = "not_run" if overall.value is None else ("pass" if overall.value >= AGREEMENT_PASS_KAPPA else "fail")
    return AgreementCheck(
        status=status,
        marked_items=len(marks),
        total_items=total_items,
        compared=len(pairs),
        kappa=round(overall.value, 3) if overall.value is not None else None,
        kappa_label=stats.landis_koch(overall.value),
        mean_difference=round(gap, 1),
        ranking=round(ranking.value, 3) if ranking.value is not None else None,
        criteria=per_criterion,
        note=" ".join(notes) or None,
    )


# =============================================================================
# Starting, stopping and planning the evaluation
# =============================================================================
def _comparable(run: JudgeRun | None, sources: Sequence[uuid.UUID], rubric_id: str | None) -> bool:
    """Can the official run count as the first judgement of a new evaluation? Only when it
    judged the same proposals against the same rubric with the same model and prompt."""
    if run is None or run.status != RunStatus.COMPLETED or run.is_stale or rubric_id is None:
        return False
    spec = get_ai_config().judge
    return (
        run.provider == spec.provider
        and run.model_name == spec.model
        and run.prompt_version == JUDGE_PROMPT_VERSION
        and str((run.retrieval_params or {}).get("rubric_id") or "") == rubric_id
        and {str(i) for i in run.submission_order} == {str(i) for i in sources}
    )


async def _rubric_id(session: AsyncSession, campaign_id: uuid.UUID) -> str | None:
    rubric = await confirmed_rubric(session, campaign_id)
    return str(rubric.id) if rubric is not None else None


def _seconds_per_call(lab: _Lab) -> float:
    """How long one scoring task took on this campaign's latest finished runs of the
    current model, or a free plan's typical pace when it has not been timed here yet."""
    model = get_ai_config().judge.model
    timed = [
        run for run in reversed(lab.runs)
        if run.model_name == model and run.status == RunStatus.COMPLETED
        and run.started_at and run.finished_at and run.completed_tasks > 0
    ][:3]
    if not timed:
        return SECONDS_PER_CALL_GUESS
    seconds = sum((run.finished_at - run.started_at).total_seconds() for run in timed)  # type: ignore[operator]
    return max(seconds / sum(run.completed_tasks for run in timed), 1.0)


def _estimate_minutes(calls: int, seconds_per_call: float) -> tuple[int, int]:
    """A time range rounded up to five minutes, with a margin: a lecturer plans around it."""
    base = calls * seconds_per_call / 60
    low = 5 * math.ceil((base + MARGIN_MINUTES[0]) / 5)
    return low, max(low + 5, 5 * math.ceil((base + MARGIN_MINUTES[1]) / 5))


async def _presets(session: AsyncSession, lab: _Lab, sources: Sequence[uuid.UUID]) -> list[PresetOption]:
    criteria = len(await awards.run_criteria(session, None, lab.campaign.id))
    reused = _comparable(lab.official, sources, await _rubric_id(session, lab.campaign.id))
    pace = _seconds_per_call(lab)
    options = []
    for preset in PRESETS.values():
        new_runs = preset.judgements - (1 if reused else 0)
        low, high = _estimate_minutes(new_runs * len(sources) * criteria, pace)
        options.append(
            PresetOption(
                key=preset.key, label=preset.label, description=preset.description, judgements=preset.judgements,
                new_runs=new_runs, minutes_low=low, minutes_high=high,
            )
        )
    return options


def _run_problem(lab: _Lab, sources: Sequence[uuid.UUID]) -> str | None:
    if lab.campaign.status not in [str(st) for st in RUN_STATES]:
        return "The evaluation can be run while the campaign is locked or in review."
    blocked = get_ai_config().judge_blocked
    if blocked:
        return f"The AI Judge cannot run with the current AI settings: {blocked}"
    if lab.active():
        return "An evaluation is running. Stop it, or wait for it to finish, before starting another."
    if not sources:
        return "No team has a processed proposal to evaluate yet."
    return None


def _progress(lab: _Lab) -> Progress | None:
    active = lab.active()
    if not active:
        return None
    runs = [run for run in lab.runs if run.study_id == active[0].study_id and run.status != RunStatus.CANCELLED]
    remaining = sum(max(run.total_tasks - run.completed_tasks, 0) for run in active)
    return Progress(
        preset=_study_meta(runs).get("preset"),
        runs_total=len(runs),
        runs_done=sum(1 for run in runs if run.status == RunStatus.COMPLETED),
        tasks_total=sum(run.total_tasks for run in runs),
        tasks_done=sum(run.completed_tasks for run in runs),
        minutes_left=max(1, math.ceil(remaining * _seconds_per_call(lab) / 60)) if remaining else 0,
        waiting_for_model=any(run.status == RunStatus.WAITING_FOR_MODEL for run in active),
    )


async def start_evaluation(s: Scope, campaign_id: uuid.UUID, body: EvaluationRunRequest) -> StudyStarted:
    """POST /campaigns/{id}/evaluation/runs: judge every proposal again with one preset.
    One evaluation at a time: the advisory lock stops a double click from queuing a second
    batch of runs and spending the AI quota twice."""
    preset = PRESETS[body.preset]
    campaign = await _campaign(s, campaign_id, RUN_STATES, "run the evaluation")
    await advisory_lock(s.session, f"evaluation:{campaign.id}")
    lab = await _load_lab(s.session, campaign)
    sources = await judge.study_sources(s.session, campaign)
    problem = _run_problem(lab, sources)
    if problem:
        raise Conflict(problem, code="CANNOT_RUN_EVALUATION")
    official = lab.official if _comparable(lab.official, sources, await _rubric_id(s.session, campaign.id)) else None
    study_id = uuid.uuid4()
    meta = {"preset": preset.key, "judgements": preset.judgements, "baseline_run_id": str(official.id) if official else None}
    runs = [
        await judge.start_run(
            s.session, s.ctx, campaign,
            purpose=RunPurpose.CONSISTENCY.value, condition_label=f"Evaluation, judgement {index} of {preset.judgements}",
            temperature=judge.OFFICIAL_TEMPERATURE, run_index=index, study_id=study_id, study=meta,
            created_by=s.user.id, ip=s.ip,
        )
        for index in range(2 if official else 1, preset.judgements + 1)
    ]
    await audit.record(
        s.session, s.ctx, "evaluation.study_started",
        owner_lecturer_id=campaign.owner_lecturer_id, campaign_id=campaign.id,
        entity_type="evaluation_study", entity_id=study_id, payload={**meta, "runs": len(runs)}, ip=s.ip,
    )
    await s.session.flush()
    return StudyStarted(study_id=study_id, runs=[judge.run_out(r) for r in runs])


async def stop_evaluation(s: Scope, campaign_id: uuid.UUID) -> StudyStopped:
    """POST /campaigns/{id}/evaluation/stop: cancel the unfinished runs. Finished runs stay
    and still count. Idempotent: when nothing is running any more, nothing is cancelled."""
    campaign = await _campaign(s, campaign_id, VIEW_STATES, "stop the evaluation")
    await advisory_lock(s.session, f"evaluation:{campaign.id}")
    active = (
        await s.session.execute(
            select(JudgeRun)
            .where(
                JudgeRun.campaign_id == campaign.id,
                JudgeRun.purpose != RunPurpose.OFFICIAL.value,
                JudgeRun.status.in_([str(st) for st in RUN_ACTIVE_STATES]),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    if not active:
        return StudyStopped(cancelled=0, kept=0)
    for run in active:
        await judge.cancel_active_run(
            s.session, s.ctx, run, campaign,
            message="Stopped by the lecturer. Judgements that had finished still count.", ip=s.ip,
        )
    study_ids = list({run.study_id for run in active})
    kept = int(
        await s.session.scalar(
            select(func.count()).select_from(JudgeRun)
            .where(JudgeRun.study_id.in_(study_ids), JudgeRun.status == RunStatus.COMPLETED.value)
        )
        or 0
    )
    await audit.record(
        s.session, s.ctx, "evaluation.study_stopped",
        owner_lecturer_id=campaign.owner_lecturer_id, campaign_id=campaign.id,
        entity_type="evaluation_study", entity_id=study_ids[0] if len(study_ids) == 1 else None,
        payload={"cancelled_runs": len(active), "kept_runs": kept}, ip=s.ip,
    )
    await s.session.flush()
    return StudyStopped(cancelled=len(active), kept=kept)


# =============================================================================
# The dashboard
# =============================================================================
async def _build_summary(s: Scope, lab: _Lab) -> EvaluationSummary:
    can_run_now = lab.campaign.status in [str(st) for st in RUN_STATES]
    sources = await judge.study_sources(s.session, lab.campaign) if can_run_now else []
    problem = _run_problem(lab, sources)
    total_items = len(await _markable(s.session, lab.campaign.id)) * len(
        await awards.run_criteria(s.session, None, lab.campaign.id)
    )
    checks = (_consistency(lab), _evidence(lab), _agreement(lab, await _marks(s.session, lab.campaign), total_items))
    measured = [c for c in checks if c.status in ("pass", "fail")]
    return EvaluationSummary(
        campaign_id=lab.campaign.id,
        status=lab.campaign.status,
        can_run=problem is None,
        run_problem=problem,
        presets=await _presets(s.session, lab, sources) if can_run_now else [],
        progress=_progress(lab),
        official_run_id=lab.official.id if lab.official else None,
        proposals=len(sources),
        checks_passed=sum(1 for c in measured if c.status == "pass"),
        checks_measured=len(measured),
        consistency=checks[0],
        evidence=checks[1],
        agreement=checks[2],
    )


async def summary(s: Scope, campaign_id: uuid.UUID) -> EvaluationSummary:
    """GET /campaigns/{id}/evaluation: the dashboard."""
    campaign = await _campaign(s, campaign_id, VIEW_STATES, "open the evaluation lab")
    return await _build_summary(s, await _load_lab(s.session, campaign))


# =============================================================================
# Blind marking (for the agreement check)
# =============================================================================
async def _markable(session: AsyncSession, campaign_id: uuid.UUID) -> list[Submission]:
    """The proposals the official Judge scores (current, processed, active team), in a
    stable shuffled order: listing them by team would hint at who wrote what."""
    rows = await session.execute(
        select(Submission)
        .join(Team, Team.id == Submission.team_id)
        .where(
            Submission.campaign_id == campaign_id,
            Submission.is_current.is_(True),
            Submission.proposal_status == ProcessingStatus.READY.value,
            Team.removed_at.is_(None),
        )
        .order_by(Submission.id)
    )
    submissions = list(rows.scalars().all())
    random.Random(str(campaign_id)).shuffle(submissions)
    return submissions


async def _rubric_criteria(session: AsyncSession, campaign_id: uuid.UUID) -> list[RubricCriterion]:
    criteria = await awards.run_criteria(session, None, campaign_id)
    if not criteria:
        raise InvalidState("The campaign has no confirmed rubric to mark against.", code="NO_RUBRIC")
    return criteria


async def _marked_count(s: Scope, campaign_id: uuid.UUID) -> int:
    return int(
        await s.session.scalar(
            select(func.count()).select_from(LecturerMark)
            .where(LecturerMark.campaign_id == campaign_id, LecturerMark.marked_by == s.user.id)
        )
        or 0
    )


async def blind_marking(s: Scope, campaign_id: uuid.UUID) -> BlindMarking:
    """GET /campaigns/{id}/evaluation/blind-marking: the proposals and criteria WITHOUT any
    AI score, quotation or team name, so the lecturer's marks are independent of the Judge."""
    campaign = await _campaign(s, campaign_id, VIEW_STATES, "open blind marking")
    criteria = await _rubric_criteria(s.session, campaign.id)
    submissions = await _markable(s.session, campaign.id)
    marks: dict[uuid.UUID, list[BlindMark]] = defaultdict(list)
    for row in await _marks(s.session, campaign):
        marks[row.submission_id].append(BlindMark(criterion_id=row.criterion_id, score=float(row.score), note=row.note))
    return BlindMarking(
        criteria=[
            BlindCriterion(
                id=c.id, code=c.code, title=c.title, descriptor=c.descriptor_text, max_score=float(c.max_score),
                levels=list(c.levels or []),
            )
            for c in criteria
        ],
        submissions=[
            BlindSubmission(
                submission_id=sub.id, label=f"Proposal {i}", word_count=sub.proposal_word_count,
                proposal_text=sub.proposal_text or "", marks=marks.get(sub.id, []),
            )
            for i, sub in enumerate(submissions, start=1)
        ],
        marked_items=await _marked_count(s, campaign.id),
        total_items=len(submissions) * len(criteria),
    )


async def save_marks(s: Scope, campaign_id: uuid.UUID, body: MarksRequest) -> MarksSaved:
    """PUT /campaigns/{id}/evaluation/marks: save (or correct) blind marks in one batch.
    Every mark is checked before anything is written, so a bad row changes nothing."""
    campaign = await _campaign(s, campaign_id, MARK_STATES, "save blind marks")
    criteria = {c.id: c for c in await _rubric_criteria(s.session, campaign.id)}
    submissions = {sub.id for sub in await _markable(s.session, campaign.id)}
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for i, mark in enumerate(body.marks):
        where = f"marks[{i}]"
        key = (mark.submission_id, mark.criterion_id)
        if key in seen:
            raise _invalid("The same proposal and criterion appear twice in this batch.", where)
        seen.add(key)
        if mark.submission_id not in submissions:
            raise _invalid("That proposal is not part of the blind-marking set.", f"{where}.submission_id")
        criterion = criteria.get(mark.criterion_id)
        if criterion is None:
            raise _invalid("That criterion is not in the confirmed rubric.", f"{where}.criterion_id")
        if mark.score > criterion.max_score:
            raise _invalid(f"The score for {criterion.code} must be between 0 and {float(criterion.max_score):g}.", f"{where}.score")
    statement = pg_insert(LecturerMark).values(
        [
            {
                "id": uuid.uuid4(), "campaign_id": campaign.id, "owner_lecturer_id": campaign.owner_lecturer_id,
                "submission_id": m.submission_id, "criterion_id": m.criterion_id, "score": m.score, "note": m.note,
                "marked_by": s.user.id,
            }
            for m in body.marks
        ]
    )
    await s.session.execute(
        statement.on_conflict_do_update(
            index_elements=[LecturerMark.submission_id, LecturerMark.criterion_id, LecturerMark.marked_by],
            set_={"score": statement.excluded.score, "note": statement.excluded.note, "updated_at": func.now()},
        )
    )
    await audit.record(
        s.session, s.ctx, "evaluation.marks_saved",
        owner_lecturer_id=campaign.owner_lecturer_id, campaign_id=campaign.id,
        entity_type="campaign", entity_id=campaign.id, payload={"marks": len(body.marks)}, ip=s.ip,
    )
    await s.session.flush()
    return MarksSaved(
        saved=len(body.marks), marked_items=await _marked_count(s, campaign.id), total_items=len(submissions) * len(criteria)
    )


# =============================================================================
# Export: the data behind the dashboard, for the report's evaluation chapter
# =============================================================================
def _cell(value: Any) -> Any:
    """Numbers stay numbers; text a spreadsheet would run as a formula gets a leading
    apostrophe (OWASP CSV injection), because team names and notes come from users."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float | Decimal):
        return value
    cell = str(value)
    return "'" + cell if cell.startswith(_FORMULA_START) else cell


def _csv(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows([_cell(v) for v in row] for row in rows)
    return buffer.getvalue()


async def export_zip(s: Scope, campaign_id: uuid.UUID) -> tuple[bytes, str]:
    """GET /campaigns/{id}/evaluation/export.zip: summary.json (the dashboard) plus
    scores.csv (every AI score of the official and evaluation runs) and agreement.csv
    (the lecturer's marks next to the AI's scores)."""
    campaign = await _campaign(s, campaign_id, VIEW_STATES, "export the evaluation data")
    lab = await _load_lab(s.session, campaign)
    report = await _build_summary(s, lab)
    codes = {c.id: c.code for c in lab.criteria.values()}
    team_codes = dict((await s.session.execute(select(Team.id, Team.code).where(Team.campaign_id == campaign.id))).all())
    scores = _csv(
        ["run_id", "purpose", "judgement", "team_code", "submission_id", "criterion_code", "status", "score", "max_score", "attempts"],
        (
            [run.id, run.purpose, run.run_index, team_codes.get(r.team_id), r.submission_id, codes.get(r.criterion_id),
             r.status, r.score, r.max_score, r.attempts]
            for run in lab.runs for r in lab.scores.get(run.id, [])
        ),
    )
    agreement = _csv(
        ["submission_id", "criterion_code", "max_score", "lecturer_score", "ai_score", "lecturer_band", "ai_band"],
        (
            [p.submission_id, p.criterion.code, p.criterion.max_score, p.lecturer, p.ai,
             _band_index(p.lecturer, p.criterion), _band_index(p.ai, p.criterion)]
            for p in _pairs(lab, await _marks(s.session, campaign))
        ),
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("summary.json", json.dumps(report.model_dump(mode="json"), indent=2))
        archive.writestr("scores.csv", scores)
        archive.writestr("agreement.csv", agreement)
    slug = re.sub(r"[^a-z0-9]+", "-", campaign.title.lower()).strip("-")[:40] or "campaign"
    return buffer.getvalue(), f"pitchfund-evaluation-{slug}-{datetime.now(UTC):%Y%m%d}.zip"
