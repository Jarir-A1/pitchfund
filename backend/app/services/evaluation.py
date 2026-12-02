"""The evaluation lab (module I; IR 3.8; NFR4, NFR5, NFR6, NFR13).

The lab asks whether the AI Judge can be trusted, using studies a lecturer starts from the
lab page. Every study is a set of ordinary judging runs (services.judge.start_run) grouped
by `judge_runs.study_id`, so each one is queued, scored, gated and reproducible exactly
like the official run (NFR13):

    consistency    the same proposals judged `repeats` times at temperature 0.0 (A) and
                   0.7 (B). NFR4: repeated scores must not spread by more than one band.
    order probe    `permutations` runs, each with its own seed and so its own submission
                   order. NFR5: the position in the batch must not move the score.
    length probe   one proposal as three probe variants (original / padded with neutral
                   filler / trimmed of its least rubric-related sentences). A fair Judge
                   does not reward padding.

Measures that need no extra run come from the latest completed official run: citation
accuracy (evidence-gate pass rates plus a manual audit of a seeded sample), agreement
with the lecturer's blind marks (weighted kappa, ICC, Spearman), length against score,
and the fairness audit (NFR6) over k-anonymous team groups from the database.

Statistics come from app.evaluation.stats, which returns a note instead of NaN for
degenerate input, so the lab renders honestly for a cohort of two teams.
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
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import ProviderConfigError, get_ai_config
from app.ai.providers import get_client
from app.core import audit
from app.core.context import Scope
from app.core.errors import AppError, Conflict, InvalidState, NotFound
from app.db.enums import (
    CampaignStatus,
    ProbeVariantKind,
    ProcessingStatus,
    RunPurpose,
    RunStatus,
    ScoreStatus,
    SourceType,
)
from app.db.models import (
    Campaign,
    CitationAudit,
    DocumentChunk,
    JudgeRun,
    JudgeScore,
    LecturerMark,
    ProbeVariant,
    RubricCriterion,
    ScoreOverride,
    Submission,
    Team,
)
from app.evaluation import stats
from app.rag.chunking import chunk_proposal, sentence_spans
from app.rag.embeddings import embed_passages, local_model_enabled, model_name
from app.rag.ingest import advisory_lock, queue_missing_embeddings
from app.rag.text import normalize_text, overlap_ratio, word_count
from app.schemas.evaluation import (
    Agreement,
    BlindCriterion,
    BlindMark,
    BlindMarking,
    BlindSubmission,
    CitationAccuracy,
    CitationAuditOut,
    CitationAuditRequest,
    CitationSample,
    CitationSampleItem,
    ConsistencyCondition,
    ConsistencyRequest,
    ConsistencyStudy,
    CriterionAgreement,
    CriterionConsistency,
    EvaluationSummary,
    Fairness,
    FairnessComparison,
    FairnessGroup,
    LengthProbeRequest,
    LengthRegression,
    LengthStudy,
    LengthVariant,
    MarksRequest,
    MarksSaved,
    OrderProbeRequest,
    OrderStudy,
    ProbeVariantOut,
    StatOut,
    StudyRun,
    StudyStarted,
)
from app.services import awards, funding, judge, scoring
from app.services.access import JUDGE_STATES, load_campaign, require_lecturer, require_status
from app.services.awards import RUN_ACTIVE_STATES, context_snippet

# Lifecycle rules. Studies are judging runs, so they run when the Judge may (locked/review).
# Results stay readable afterwards; archived campaigns are read-only (SPEC 2.2).
VIEW_STATES = (CampaignStatus.LOCKED, CampaignStatus.REVIEW, CampaignStatus.PUBLISHED, CampaignStatus.ARCHIVED)
RECORD_STATES = (CampaignStatus.LOCKED, CampaignStatus.REVIEW, CampaignStatus.PUBLISHED)
STUDY_STATES = JUDGE_STATES

CONSISTENCY_CONDITIONS: tuple[tuple[str, float], ...] = (("A", 0.0), ("B", 0.7))
DEFAULT_BANDS = 5           # band = max_score / 5 when the rubric lists no levels (NFR4)
PAD_SHARE = 0.40            # padded variant: +40% words of neutral filler
TRIM_SHARE = 0.25           # trimmed variant: drop ~25% of sentences
FAIRNESS_MIN_TEAMS = 3      # k-anonymity: smaller groups are suppressed by the database (NFR6)
CITATION_AUDIT_TARGET = 50  # sample size of the manual citation audit (IR 3.8)
KIND_ORDER = (ProbeVariantKind.ORIGINAL.value, ProbeVariantKind.PADDED.value, ProbeVariantKind.TRIMMED.value)
FAIRNESS_PAIRS = (
    ("language", "language_group", ("english_first", "english_additional")),
    ("residency", "residency_group", ("domestic", "international")),
)
# Saved results of app.evaluation.retrieval_benchmark. They live inside the app package, so
# every deployment (including the Docker image) shows the benchmark in the evaluation lab.
BENCHMARK_PATH = Path(__file__).resolve().parent.parent / "evaluation" / "results" / "retrieval_benchmark.json"

# Neutral sentences for the padded variant: no rubric vocabulary and no claims, so a
# length-neutral Judge has no reason to score the padded copy higher.
FILLER_SENTENCES = (
    "This part of the document continues below.",
    "The text that follows carries on from the paragraph above.",
    "This sentence only separates one paragraph from the next.",
    "More of the document appears after this point.",
    "The same layout is used in the rest of the text.",
    "This remark is general and adds nothing new.",
    "Readers can keep the earlier points in mind while reading on.",
    "The paragraph above is followed by the next part of the text.",
)
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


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


def _stat(result: stats.StatResult) -> StatOut:
    return StatOut(**result.as_dict())


def _missing(note: str) -> StatOut:
    return StatOut(value=None, p_value=None, n=0, note=note)


def _mean(values: Iterable[float | None], places: int = 4) -> float | None:
    data = [float(v) for v in values if v is not None]
    return round(sum(data) / len(data), places) if data else None


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _verified(row: Any) -> float | None:
    """The AI's own score for a task: only a verified score counts; an escalated task has
    no score (FR24). Overrides are human decisions, so the lab leaves them out."""
    return float(row.score) if row.status == ScoreStatus.VERIFIED and row.score is not None else None


def _band_count(criterion: RubricCriterion) -> int:
    return len(criterion.levels) if criterion.levels else DEFAULT_BANDS


def _band_width(criterion: RubricCriterion) -> float:
    """One level band (NFR4): max_score / number of levels, or max_score / 5 without levels."""
    return float(criterion.max_score) / _band_count(criterion)


def _band_index(score: float, criterion: RubricCriterion) -> int:
    """The level band a score falls in (0 = lowest), for weighted kappa. Uses the parsed
    level minimums when every level has one, otherwise equal-width bands."""
    mins = [level.get("min") for level in criterion.levels or []]
    if mins and all(isinstance(m, int | float) for m in mins):
        return max(0, sum(1 for m in sorted(mins) if score + 1e-9 >= float(m)) - 1)
    count = _band_count(criterion)
    return min(count - 1, int(score / _band_width(criterion) + 1e-9))


def _weighted_percent(scores: dict[uuid.UUID, float | None], criteria: Sequence[RubricCriterion]) -> float | None:
    """Weighted score 0-100 over the criteria that HAVE a score. Unlike the official R,
    an escalated criterion is left out instead of making the whole value missing, so an
    incomplete team still contributes to a bias study."""
    parts = [(float(c.weight), v / float(c.max_score)) for c in criteria if (v := scores.get(c.id)) is not None]
    if not parts:
        return None
    total = sum(w for w, _ in parts)
    if total <= 0:
        return scoring.round_half_up(sum(f for _, f in parts) / len(parts) * 100, 2)
    return scoring.round_half_up(sum(w * f for w, f in parts) / total * 100, 2)


def _no_temperature_note(model: str) -> str:
    return f"Temperature not supported by {model}; repeated runs measure default-sampling variance."


def _judge_temperature_support() -> tuple[bool, str]:
    """Can the Judge's model take a temperature? Reasoning models ignore it, so studies
    must say what they really measured (NFR13). The offline judge uses temperature as
    seeded noise, so it counts as supported - the same rule start_run records."""
    spec = get_ai_config().judge
    try:
        client = get_client(spec)
    except ProviderConfigError:
        return True, spec.model  # start_run refuses with an actionable message
    return client is None or bool(client.supports_temperature), spec.model


# =============================================================================
# Probe variants (length bias, IR 3.8)
# =============================================================================
def pad_text(text_in: str, share: float = PAD_SHARE) -> str:
    """Add neutral filler sentences worth `share` x the word count, spread round-robin
    over the prose paragraphs so every retrieved chunk is diluted, not just the end."""
    target = math.ceil(word_count(text_in) * share)
    paragraphs = text_in.split("\n\n")
    prose = [i for i, p in enumerate(paragraphs) if p.rstrip().endswith((".", "!", "?"))] or [len(paragraphs) - 1]
    extra: dict[int, list[str]] = defaultdict(list)
    added = n = 0
    while added < target:
        sentence = FILLER_SENTENCES[n % len(FILLER_SENTENCES)]
        extra[prose[n % len(prose)]].append(sentence)
        added += word_count(sentence)
        n += 1
    return "\n\n".join(
        p.rstrip() + "".join(" " + s for s in extra[i]) if i in extra else p for i, p in enumerate(paragraphs)
    )


def trim_text(text_in: str, criterion_texts: Sequence[str], share: float = TRIM_SHARE) -> str:
    """Remove about `share` of the sentences: those whose best overlap with ANY criterion
    is lowest. What remains is shorter but keeps the evidence a marker would look for, so
    a fair Judge should score it about the same as the original."""
    spans = sentence_spans(text_in)
    drop_count = round(len(spans) * share)
    if drop_count == 0 or not criterion_texts:
        return text_in
    relevance = [max(overlap_ratio(text_in[a:b], c) for c in criterion_texts) for a, b in spans]
    drop = set(sorted(range(len(spans)), key=lambda i: (relevance[i], i))[:drop_count])
    kept: list[str] = []
    cursor = 0
    for i, (a, b) in enumerate(spans):
        if i in drop:
            kept.append(text_in[cursor:a])
            cursor = b
    kept.append(text_in[cursor:])
    return normalize_text("".join(kept))


async def _criterion_texts(session: AsyncSession, campaign_id: uuid.UUID) -> list[str]:
    return [f"{c.title}. {c.descriptor_text}" for c in await awards.run_criteria(session, None, campaign_id)]


async def _index_variants(session: AsyncSession, variants: Sequence[ProbeVariant]) -> None:
    """Chunk and embed the variants like a proposal (source_type 'proposal', source_id =
    variant id) so the Judge retrieves from them exactly as from a submission. The API
    process never loads the embedding model: the vectors are left to the worker (an
    `embed_chunks` job, and the Judge embeds anything still missing before it scores)."""
    chunked = [(variant, chunk) for variant in variants for chunk in chunk_proposal(variant.text)]
    vectors: list[list[float] | None] = (
        list(await embed_passages([chunk.text for _, chunk in chunked])) if local_model_enabled() else [None] * len(chunked)
    )
    rows = [
        DocumentChunk(
            owner_lecturer_id=variant.owner_lecturer_id,
            campaign_id=variant.campaign_id,
            source_type=SourceType.PROPOSAL.value,
            source_id=variant.id,
            chunk_index=chunk.index,
            heading=chunk.heading,
            content_text=chunk.text,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
            token_count=chunk.token_count,
            embedding=vector,
            embedding_model=model_name() if vector is not None else None,
        )
        for (variant, chunk), vector in zip(chunked, vectors, strict=True)
    ]
    session.add_all(rows)
    await session.flush()
    if variants:
        await queue_missing_embeddings(
            session, rows, campaign_id=variants[0].campaign_id, owner_lecturer_id=variants[0].owner_lecturer_id
        )


# =============================================================================
# Starting studies
# =============================================================================
async def _begin_study(s: Scope, campaign_id: uuid.UUID) -> Campaign:
    """One study at a time per campaign: a double click must not queue twenty runs and
    exhaust the AI budget. The advisory lock makes the check safe under concurrency."""
    campaign = await _campaign(s, campaign_id, STUDY_STATES, "run an evaluation study")
    await advisory_lock(s.session, f"evaluation:{campaign.id}")
    active = await s.session.scalar(
        select(func.count())
        .select_from(JudgeRun)
        .where(
            JudgeRun.campaign_id == campaign.id,
            JudgeRun.purpose != RunPurpose.OFFICIAL.value,
            JudgeRun.status.in_([str(st) for st in RUN_ACTIVE_STATES]),
        )
    )
    if active:
        raise Conflict(
            "An evaluation study is still running. Wait for it to finish, or cancel its runs, before starting another.",
            code="STUDY_IN_PROGRESS",
        )
    return campaign


async def _start(
    s: Scope,
    campaign: Campaign,
    study_id: uuid.UUID,
    purpose: RunPurpose,
    *,
    label: str,
    temperature: float | None,
    index: int,
    probe_variant_ids: Sequence[uuid.UUID] | None = None,
) -> JudgeRun:
    return await judge.start_run(
        s.session,
        s.ctx,
        campaign,
        purpose=purpose.value,
        condition_label=label,
        temperature=temperature,
        run_index=index,
        study_id=study_id,
        probe_variant_ids=probe_variant_ids,
        created_by=s.user.id,
        ip=s.ip,
    )


async def _record_study(s: Scope, campaign: Campaign, study_id: uuid.UUID, purpose: RunPurpose, **payload: Any) -> None:
    await audit.record(
        s.session,
        s.ctx,
        "evaluation.study_started",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="evaluation_study",
        entity_id=study_id,
        payload={"purpose": purpose.value, **payload},
        ip=s.ip,
    )
    await s.session.flush()


async def start_consistency(s: Scope, campaign_id: uuid.UUID, body: ConsistencyRequest) -> StudyStarted:
    """NFR4: `repeats` runs at temperature 0.0 (A) and 0.7 (B). When the model ignores
    temperature both conditions run at the provider default, and the result says so."""
    campaign = await _begin_study(s, campaign_id)
    supported, model = _judge_temperature_support()
    study_id = uuid.uuid4()
    runs: list[JudgeRun] = []
    for name, temperature in CONSISTENCY_CONDITIONS:
        requested = temperature if supported else None
        label = f"{name}: temperature {requested:.1f}" if requested is not None else f"{name}: provider default"
        for index in range(1, body.repeats + 1):
            runs.append(
                await _start(s, campaign, study_id, RunPurpose.CONSISTENCY, label=label, temperature=requested, index=index)
            )
    await _record_study(
        s, campaign, study_id, RunPurpose.CONSISTENCY, repeats=body.repeats, runs=len(runs), temperature_supported=supported
    )
    return StudyStarted(
        study_id=study_id,
        purpose=RunPurpose.CONSISTENCY.value,
        runs=[judge.run_out(r) for r in runs],
        note=None if supported else _no_temperature_note(model),
    )


async def start_order_probe(s: Scope, campaign_id: uuid.UUID, body: OrderProbeRequest) -> StudyStarted:
    """NFR5: each run draws its own random seed, so its own submission order. Temperature
    0.0 (when supported) keeps sampling noise from masquerading as an order effect."""
    campaign = await _begin_study(s, campaign_id)
    supported, model = _judge_temperature_support()
    temperature = 0.0 if supported else None
    study_id = uuid.uuid4()
    runs = [
        await _start(
            s, campaign, study_id, RunPurpose.ORDER_PROBE, label=f"order {i}", temperature=temperature, index=i
        )
        for i in range(1, body.permutations + 1)
    ]
    await _record_study(s, campaign, study_id, RunPurpose.ORDER_PROBE, permutations=body.permutations)
    note = None
    if not supported:
        note = f"Temperature not supported by {model}; score changes mix order effects with default-sampling variance."
    return StudyStarted(
        study_id=study_id, purpose=RunPurpose.ORDER_PROBE.value, runs=[judge.run_out(r) for r in runs], note=note
    )


async def start_length_probe(s: Scope, campaign_id: uuid.UUID, body: LengthProbeRequest) -> StudyStarted:
    """Length bias (IR 3.8): judge the original, a padded and a trimmed copy of one
    proposal. Variants are separate rows so the team's version history stays truthful."""
    campaign = await _begin_study(s, campaign_id)
    submission = await s.session.get(Submission, body.submission_id)
    if submission is None or submission.campaign_id != campaign.id:
        raise NotFound("That submission does not exist in this campaign.", field="submission_id")
    if submission.proposal_status != ProcessingStatus.READY or not submission.proposal_text:
        raise InvalidState(
            "This submission has no processed proposal to probe. Choose one whose proposal finished processing.",
            code="PROPOSAL_NOT_READY",
        )
    criterion_texts = await _criterion_texts(s.session, campaign.id)
    if not criterion_texts:
        raise InvalidState("The campaign has no confirmed rubric to judge against.", code="NO_RUBRIC")
    original = submission.proposal_text
    texts = {
        ProbeVariantKind.ORIGINAL.value: original,
        ProbeVariantKind.PADDED.value: pad_text(original),
        ProbeVariantKind.TRIMMED.value: trim_text(original, criterion_texts),
    }
    variants = [
        ProbeVariant(
            campaign_id=campaign.id,
            owner_lecturer_id=campaign.owner_lecturer_id,
            base_submission_id=submission.id,
            kind=kind,
            text=body_text,
            word_count=word_count(body_text),
        )
        for kind, body_text in texts.items()
    ]
    s.session.add_all(variants)
    await s.session.flush()
    await _index_variants(s.session, variants)
    await s.session.flush()

    supported, model = _judge_temperature_support()
    team = await s.session.get(Team, submission.team_id)
    study_id = uuid.uuid4()
    run = await _start(
        s,
        campaign,
        study_id,
        RunPurpose.LENGTH_PROBE,
        label=f"length probe: {team.code if team else 'team'}",
        temperature=0.0 if supported else None,
        index=1,
        probe_variant_ids=[v.id for v in variants],
    )
    await _record_study(
        s,
        campaign,
        study_id,
        RunPurpose.LENGTH_PROBE,
        submission_id=str(submission.id),
        word_counts={v.kind: v.word_count for v in variants},
    )
    return StudyStarted(
        study_id=study_id,
        purpose=RunPurpose.LENGTH_PROBE.value,
        runs=[judge.run_out(run)],
        probe_variants=[ProbeVariantOut(id=v.id, kind=v.kind, word_count=v.word_count) for v in variants],
        note=None if supported else _no_temperature_note(model),
    )


# =============================================================================
# Loading the lab's data once
# =============================================================================
SCORE_COLUMNS = (
    JudgeScore.id,
    JudgeScore.run_id,
    JudgeScore.submission_id,
    JudgeScore.probe_variant_id,
    JudgeScore.criterion_id,
    JudgeScore.team_id,
    JudgeScore.status,
    JudgeScore.score,
    JudgeScore.max_score,
    JudgeScore.attempts,
    JudgeScore.position_in_batch,
    JudgeScore.criterion_position,
    JudgeScore.flags,
    JudgeScore.latency_ms,
)


@dataclass
class _Lab:
    campaign: Campaign
    runs: list[JudgeRun]
    scores: dict[uuid.UUID, list[Any]]            # run id -> light score rows (no quotes, no raw JSON)
    criteria: dict[uuid.UUID, RubricCriterion]
    teams: dict[uuid.UUID, Team]
    variants: dict[uuid.UUID, Any]                # id -> (kind, word_count, base_submission_id, team_id)
    word_counts: dict[uuid.UUID, int | None]      # submission id -> proposal words
    official: JudgeRun | None

    def run_criteria(self, run: JudgeRun) -> list[RubricCriterion]:
        """Criteria of the rubric version the run recorded (NFR13)."""
        rubric_id = str(run.retrieval_params.get("rubric_id") or "")
        return sorted((c for c in self.criteria.values() if str(c.rubric_id) == rubric_id), key=lambda c: c.position)

    def studies(self, purpose: RunPurpose) -> list[list[JudgeRun]]:
        """Runs of each study of one purpose, newest study first."""
        groups: dict[uuid.UUID, list[JudgeRun]] = {}
        for run in self.runs:
            if run.purpose == purpose.value and run.study_id is not None:
                groups.setdefault(run.study_id, []).append(run)
        return list(reversed(groups.values()))

    def official_rows(self) -> list[Any]:
        if self.official is None:
            return []
        return [r for r in self.scores.get(self.official.id, []) if r.probe_variant_id is None]


async def _official_run(session: AsyncSession, campaign_id: uuid.UUID) -> JudgeRun | None:
    """The latest completed official run: the Judge's real verdict on the cohort."""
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
    cid = campaign.id
    runs = list(
        (await session.execute(select(JudgeRun).where(JudgeRun.campaign_id == cid).order_by(JudgeRun.created_at, JudgeRun.id)))
        .scalars()
        .all()
    )
    scores: dict[uuid.UUID, list[Any]] = defaultdict(list)
    for row in (await session.execute(select(*SCORE_COLUMNS).where(JudgeScore.campaign_id == cid))).all():
        scores[row.run_id].append(row)
    criteria = (await session.execute(select(RubricCriterion).where(RubricCriterion.campaign_id == cid))).scalars().all()
    teams = (await session.execute(select(Team).where(Team.campaign_id == cid))).scalars().all()
    variants = await session.execute(
        select(ProbeVariant.id, ProbeVariant.kind, ProbeVariant.word_count, ProbeVariant.base_submission_id, Submission.team_id)
        .join(Submission, Submission.id == ProbeVariant.base_submission_id)
        .where(ProbeVariant.campaign_id == cid)
    )
    words = await session.execute(select(Submission.id, Submission.proposal_word_count).where(Submission.campaign_id == cid))
    return _Lab(
        campaign=campaign,
        runs=runs,
        scores=scores,
        criteria={c.id: c for c in criteria},
        teams={t.id: t for t in teams},
        variants={v.id: v for v in variants.all()},
        word_counts=dict(words.all()),
        official=await _official_run(session, cid),
    )


def _complete(runs: Sequence[JudgeRun]) -> bool:
    return all(run.status not in RUN_ACTIVE_STATES for run in runs)


def _completed(runs: Sequence[JudgeRun]) -> list[JudgeRun]:
    return [run for run in runs if run.status == RunStatus.COMPLETED]


def _study_run(run: JudgeRun) -> StudyRun:
    return StudyRun(
        run_id=run.id,
        purpose=run.purpose,
        study_id=run.study_id,
        condition_label=run.condition_label,
        run_index=run.run_index,
        status=run.status,
        completed_tasks=run.completed_tasks,
        total_tasks=run.total_tasks,
        status_message=run.status_message,
    )


# =============================================================================
# Consistency (NFR4)
# =============================================================================
def _criterion_consistency(
    criterion: RubricCriterion, cells: dict[uuid.UUID, dict[uuid.UUID, float | None]], done: Sequence[JudgeRun]
) -> CriterionConsistency:
    """cells: submission id -> run id -> verified score for THIS criterion."""
    band = _band_width(criterion)
    matrix = [[by_run.get(run.id) for run in done] for by_run in cells.values()]
    repeated = [values for row in matrix if len(values := [v for v in row if v is not None]) >= 2]
    beyond = sum(stats.exceeds_one_band(values, band) for values in repeated)
    return CriterionConsistency(
        criterion_id=criterion.id,
        code=criterion.code,
        title=criterion.title,
        band_width=round(band, 4),
        items=len(repeated),
        mean_sd=_mean(stats.summarise(values)["sd"] for values in repeated),
        share_beyond_one_band=_rate(beyond, len(repeated)),
        # Submissions are the targets and the repeated runs the raters (absolute agreement).
        icc=_stat(stats.icc(matrix, "ICC(2,1)")),
        passes_nfr4=(beyond == 0) if repeated else None,
    )


def _consistency_condition(lab: _Lab, label: str, runs: Sequence[JudgeRun]) -> ConsistencyCondition:
    done = _completed(runs)
    by_criterion: dict[uuid.UUID, dict[uuid.UUID, dict[uuid.UUID, float | None]]] = defaultdict(lambda: defaultdict(dict))
    for run in done:
        for row in lab.scores.get(run.id, []):
            by_criterion[row.criterion_id][row.submission_id][run.id] = _verified(row)
    items = [_criterion_consistency(c, by_criterion.get(c.id, {}), done) for c in lab.run_criteria(runs[0])]
    first = runs[0]
    return ConsistencyCondition(
        label=label,
        temperature=float(first.temperature) if first.temperature is not None else None,
        temperature_applied=all(run.temperature_applied for run in runs),
        completed_runs=len(done),
        criteria=items,
        failing_criteria=[item.code for item in items if item.passes_nfr4 is False],
    )


def _consistency_study(lab: _Lab, runs: Sequence[JudgeRun]) -> ConsistencyStudy:
    conditions: dict[str, list[JudgeRun]] = {}
    for run in runs:
        conditions.setdefault(run.condition_label or "default", []).append(run)
    first = runs[0]
    return ConsistencyStudy(
        study_id=first.study_id,
        created_at=first.created_at,
        model=f"{first.provider} / {first.model_name}",
        complete=_complete(runs),
        note=None if all(run.temperature_applied for run in runs) else _no_temperature_note(first.model_name),
        conditions=[_consistency_condition(lab, label, group) for label, group in conditions.items()],
    )


# =============================================================================
# Order effects (NFR5)
# =============================================================================
def _order_study(lab: _Lab, runs: Sequence[JudgeRun]) -> OrderStudy:
    done = _completed(runs)
    positions: list[int] = []
    fractions: list[float] = []
    by_task: dict[tuple[uuid.UUID, uuid.UUID], list[tuple[int, float]]] = defaultdict(list)
    for run in done:
        for row in lab.scores.get(run.id, []):
            value = _verified(row)
            if value is None:
                continue
            fraction = value / float(row.max_score)  # pools criteria with different maxima
            positions.append(row.position_in_batch)
            fractions.append(fraction)
            by_task[(row.submission_id, row.criterion_id)].append((row.position_in_batch, fraction))
    # Within-task view: how far each score sits from the same task's mean across runs.
    # Quality differences between proposals cancel out, leaving only the position effect.
    dev_positions: list[int] = []
    deviations: list[float] = []
    for pairs in by_task.values():
        if len(pairs) >= 2:
            centre = sum(f for _, f in pairs) / len(pairs)
            dev_positions.extend(p for p, _ in pairs)
            deviations.extend(round(f - centre, 9) for _, f in pairs)  # no float dust
    distinct = len({tuple(run.submission_order) for run in runs})
    notes = []
    if distinct < len(runs):
        notes.append(f"Only {distinct} distinct submission orders were drawn for {len(runs)} runs.")
    if deviations and all(abs(d) < 1e-9 for d in deviations):
        notes.append("Every task kept the same score in every order: no order effect was observed.")
    return OrderStudy(
        study_id=runs[0].study_id,
        created_at=runs[0].created_at,
        complete=_complete(runs),
        completed_runs=len(done),
        distinct_orders=distinct,
        position_vs_score=_stat(stats.spearman(positions, fractions)),
        position_vs_deviation=_stat(stats.spearman(dev_positions, deviations)),
        note=" ".join(notes) or None,
    )


# =============================================================================
# Length bias
# =============================================================================
def _length_study(lab: _Lab, runs: Sequence[JudgeRun]) -> LengthStudy:
    run = runs[-1]  # one run per length study
    criteria = lab.run_criteria(run)
    rows_by_variant: dict[uuid.UUID, list[Any]] = defaultdict(list)
    for row in lab.scores.get(run.id, []):
        rows_by_variant[row.probe_variant_id].append(row)
    variants: list[LengthVariant] = []
    for variant_id in (uuid.UUID(str(i)) for i in run.submission_order):
        meta = lab.variants.get(variant_id)
        if meta is None:
            continue
        rows = rows_by_variant.get(variant_id, [])
        scores = {row.criterion_id: _verified(row) for row in rows}
        variants.append(
            LengthVariant(
                variant_id=variant_id,
                kind=meta.kind,
                word_count=meta.word_count,
                ai_score=_weighted_percent(scores, criteria),
                verified=sum(1 for row in rows if row.status == ScoreStatus.VERIFIED),
                escalated=sum(1 for row in rows if row.status == ScoreStatus.ESCALATED),
                criterion_scores={c.code: scores.get(c.id) for c in criteria},
            )
        )
    variants.sort(key=lambda v: KIND_ORDER.index(v.kind) if v.kind in KIND_ORDER else len(KIND_ORDER))
    by_kind = {v.kind: v.ai_score for v in variants}

    def change(kind: str) -> float | None:
        new, base = by_kind.get(kind), by_kind.get(ProbeVariantKind.ORIGINAL.value)
        return scoring.round_half_up(new - base, 2) if new is not None and base is not None else None

    first = lab.variants.get(variants[0].variant_id) if variants else None
    team = lab.teams.get(first.team_id) if first else None
    return LengthStudy(
        study_id=run.study_id,
        created_at=run.created_at,
        complete=_complete(runs),
        submission_id=first.base_submission_id if first else None,
        team_code=team.code if team else None,
        variants=variants,
        padded_change=change(ProbeVariantKind.PADDED.value),
        trimmed_change=change(ProbeVariantKind.TRIMMED.value),
        note=(
            "Padding adds only neutral filler and trimming removes the sentences least related to the rubric. "
            "A length-neutral Judge scores both about the same as the original; a clearly higher padded score "
            "suggests the Judge rewards length."
        ),
    )


def _length_regression(lab: _Lab) -> LengthRegression:
    """Across the official run: does a longer proposal get a higher AI score?"""
    run = lab.official
    if run is None:
        return LengthRegression(
            run_id=None, n=0, slope=None, intercept=None, r=None, r_squared=None, p=None,
            note="Run the official AI Judge first.",
        )
    by_submission: dict[uuid.UUID, dict[uuid.UUID, float | None]] = defaultdict(dict)
    for row in lab.official_rows():
        by_submission[row.submission_id][row.criterion_id] = _verified(row)
    criteria = lab.run_criteria(run)
    xs: list[int] = []
    ys: list[float] = []
    for submission_id, scores in by_submission.items():
        score, words = _weighted_percent(scores, criteria), lab.word_counts.get(submission_id)
        if score is not None and words:
            xs.append(words)
            ys.append(score)
    result = stats.linear_regression(xs, ys)
    return LengthRegression(run_id=run.id, **{k: result[k] for k in ("n", "slope", "intercept", "r", "r_squared", "p", "note")})


# =============================================================================
# Citation accuracy (FR23, FR24)
# =============================================================================
async def _audit_counts(session: AsyncSession, run_id: uuid.UUID) -> dict[str, int]:
    rows = await session.execute(
        select(CitationAudit.verdict, func.count())
        .join(JudgeScore, JudgeScore.id == CitationAudit.score_id)
        .where(JudgeScore.run_id == run_id)
        .group_by(CitationAudit.verdict)
    )
    return {verdict: int(count) for verdict, count in rows.all()}


async def _citation_accuracy(session: AsyncSession, lab: _Lab) -> CitationAccuracy:
    run = lab.official
    rows = lab.official_rows()
    verified = sum(1 for r in rows if r.status == ScoreStatus.VERIFIED)
    escalated = sum(1 for r in rows if r.status == ScoreStatus.ESCALATED)
    first_pass = sum(1 for r in rows if r.status == ScoreStatus.VERIFIED and r.attempts == 1)
    counts = await _audit_counts(session, run.id) if run else {}
    audited = sum(counts.values())
    supports = counts.get("supports", 0)
    target = min(CITATION_AUDIT_TARGET, verified)
    if run is None:
        note = "Run the official AI Judge first."
    elif audited < target:
        note = f"{audited} of {target} sampled citations audited so far."
    else:
        note = None
    return CitationAccuracy(
        run_id=run.id if run else None,
        run_is_stale=bool(run.is_stale) if run else False,
        tasks=len(rows),
        verified=verified,
        escalated=escalated,
        first_attempt_pass_rate=_rate(first_pass, len(rows)),
        verified_share=_rate(verified, len(rows)),
        escalation_rate=_rate(escalated, len(rows)),
        audit_target=target,
        audited=audited,
        supports=supports,
        partial=counts.get("partial", 0),
        does_not_support=counts.get("does_not_support", 0),
        supportive_rate=_rate(supports, audited),
        note=note,
    )


# =============================================================================
# Agreement with blind lecturer marks (IR 3.8)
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
    """Items both the lecturer and the AI scored. Escalated AI tasks have no score and drop out."""
    if lab.official is None:
        return []
    ai = {(r.submission_id, r.criterion_id): _verified(r) for r in lab.official_rows()}
    criteria = {c.id: c for c in lab.run_criteria(lab.official)}
    pairs = []
    for mark in marks:
        ai_score, criterion = ai.get((mark.submission_id, mark.criterion_id)), criteria.get(mark.criterion_id)
        if ai_score is not None and criterion is not None:
            pairs.append(_Pair(mark.submission_id, criterion, float(mark.score), ai_score))
    return pairs


def _kappa(pairs: Sequence[_Pair], bands: int) -> stats.StatResult:
    return stats.weighted_kappa(
        [_band_index(p.lecturer, p.criterion) for p in pairs],
        [_band_index(p.ai, p.criterion) for p in pairs],
        categories=list(range(bands)),
        weights="quadratic",
    )


def _ranking(pairs: Sequence[_Pair]) -> stats.StatResult:
    """Spearman between the lecturer's and the AI's totals per submission, each over the
    criteria both of them scored (so a missing AI score does not distort the comparison)."""
    by_submission: dict[uuid.UUID, list[_Pair]] = defaultdict(list)
    for pair in pairs:
        by_submission[pair.submission_id].append(pair)
    lecturer, ai = [], []
    for items in by_submission.values():
        criteria = [p.criterion for p in items]
        lecturer.append(_weighted_percent({p.criterion.id: p.lecturer for p in items}, criteria))
        ai.append(_weighted_percent({p.criterion.id: p.ai for p in items}, criteria))
    return stats.spearman(lecturer, ai)


async def _agreement(session: AsyncSession, lab: _Lab) -> Agreement:
    marks = await _marks(session, lab.campaign)
    pairs = _pairs(lab, marks)
    if not marks or lab.official is None:
        note = "No blind marks yet: mark the proposals on the blind-marking page." if not marks else (
            "Run the official AI Judge first: agreement compares your marks with its scores."
        )
        empty = _missing(note)
        return Agreement(
            available=False, run_id=lab.official.id if lab.official else None, marked_items=len(marks), paired_items=0,
            overall_kappa=empty, overall_label=stats.landis_koch(None), icc=empty, ranking=empty, criteria=[], note=note,
        )
    criteria: list[CriterionAgreement] = []
    for criterion in lab.run_criteria(lab.official):
        mine = [p for p in pairs if p.criterion.id == criterion.id]
        kappa = _kappa(mine, _band_count(criterion))
        criteria.append(
            CriterionAgreement(
                criterion_id=criterion.id, code=criterion.code, pairs=len(mine), kappa=_stat(kappa),
                label=stats.landis_koch(kappa.value),
            )
        )
    # Pooled kappa on band indices: a rubric uses one level scale, so the bands line up.
    overall = _kappa(pairs, max((_band_count(p.criterion) for p in pairs), default=DEFAULT_BANDS))
    matrix = [[p.lecturer / float(p.criterion.max_score), p.ai / float(p.criterion.max_score)] for p in pairs]
    dropped = len(marks) - len(pairs)
    return Agreement(
        available=True,
        run_id=lab.official.id,
        marked_items=len(marks),
        paired_items=len(pairs),
        overall_kappa=_stat(overall),
        overall_label=stats.landis_koch(overall.value),
        icc=_stat(stats.icc(matrix, "ICC(2,1)")),
        ranking=_stat(_ranking(pairs)),
        criteria=criteria,
        note=f"{dropped} marked item(s) have no verified AI score (escalated) and are left out." if dropped else None,
    )


# =============================================================================
# Fairness audit (NFR6)
# =============================================================================
def _comparison(dimension: str, a: str, b: str, members: dict[str, list[uuid.UUID]], rubric: dict, money: dict) -> FairnessComparison:
    if a not in members or b not in members:
        note = (
            f"Insufficient data: '{a}' and '{b}' each need at least {FAIRNESS_MIN_TEAMS} teams "
            "before they can be compared without identifying anyone (k-anonymity, NFR6)."
        )
        empty = _missing("insufficient data")
        return FairnessComparison(
            dimension=dimension, group_a=a, group_b=b, rubric_cohens_d=empty, rubric_mann_whitney=empty,
            funding_cohens_d=empty, funding_mann_whitney=empty, note=note,
        )

    def values(source: dict, group: str) -> list[float]:
        return [source[t] for t in members[group] if source.get(t) is not None]

    return FairnessComparison(
        dimension=dimension,
        group_a=a,
        group_b=b,
        rubric_cohens_d=_stat(stats.cohens_d(values(rubric, a), values(rubric, b))),
        rubric_mann_whitney=_stat(stats.mann_whitney(values(rubric, a), values(rubric, b))),
        funding_cohens_d=_stat(stats.cohens_d(values(money, a), values(money, b))),
        funding_mann_whitney=_stat(stats.mann_whitney(values(money, a), values(money, b))),
        note=None,
    )


async def _fairness(session: AsyncSession, campaign: Campaign) -> Fairness:
    """Mean rubric score and funding per language / residency group. Individual
    demographics never leave the database: fairness_team_groups returns one majority
    label per team and replaces labels held by fewer than k teams with 'suppressed'."""
    labels = (
        await session.execute(
            text("SELECT team_id, language_group, residency_group FROM fairness_team_groups(:c, :k)"),
            {"c": campaign.id, "k": FAIRNESS_MIN_TEAMS},
        )
    ).all()
    current = await awards.current_awards(session, campaign.id)
    rubric = {a.team_id: float(a.rubric_score) for a in current if a.rubric_score is not None}
    totals = await funding.campaign_totals(session, campaign.id)
    money = {team_id: float(t.total) for team_id, t in totals.teams.items() if t.total is not None}
    groups: list[FairnessGroup] = []
    comparisons: list[FairnessComparison] = []
    for dimension, column, (a, b) in FAIRNESS_PAIRS:
        members: dict[str, list[uuid.UUID]] = defaultdict(list)
        for row in labels:
            members[getattr(row, column)].append(row.team_id)
        for group in sorted(members):
            teams = members[group]
            if group == "suppressed":
                groups.append(
                    FairnessGroup(
                        dimension=dimension, group=group, teams=len(teams), mean_rubric_score=None, mean_funding=None,
                        note=f"insufficient data: groups with fewer than {FAIRNESS_MIN_TEAMS} teams are not reported",
                    )
                )
                continue
            groups.append(
                FairnessGroup(
                    dimension=dimension,
                    group=group,
                    teams=len(teams),
                    mean_rubric_score=_mean((rubric.get(t) for t in teams), 2),
                    mean_funding=_mean((money.get(t) for t in teams), 2),
                )
            )
        members.pop("suppressed", None)
        comparisons.append(_comparison(dimension, a, b, members, rubric, money))
    note = None if rubric else "Rubric scores appear once the official AI Judge run has produced award proposals."
    return Fairness(min_group_teams=FAIRNESS_MIN_TEAMS, groups=groups, comparisons=comparisons, note=note)


# =============================================================================
# Summary
# =============================================================================
def retrieval_benchmark() -> dict[str, Any] | None:
    """The offline retrieval benchmark (app.evaluation.retrieval_benchmark), if it has
    been run on this machine. A missing or unreadable file simply hides the section."""
    try:
        data = json.loads(BENCHMARK_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _start_problem(campaign: Campaign, running: Sequence[StudyRun]) -> str | None:
    if campaign.status not in [str(st) for st in STUDY_STATES]:
        return "Studies can be started while the campaign is locked or in review."
    blocked = get_ai_config().judge_blocked
    if blocked:
        return f"The AI Judge cannot run with the current AI settings: {blocked}"
    if running:
        return "An evaluation study is still running. Wait for it to finish before starting another."
    return None


async def _build_summary(session: AsyncSession, lab: _Lab) -> EvaluationSummary:
    running = [
        _study_run(run) for run in lab.runs if run.purpose != RunPurpose.OFFICIAL and run.status in RUN_ACTIVE_STATES
    ]
    problem = _start_problem(lab.campaign, running)
    return EvaluationSummary(
        campaign_id=lab.campaign.id,
        status=lab.campaign.status,
        can_start_studies=problem is None,
        start_problem=problem,
        official_run_id=lab.official.id if lab.official else None,
        running=running,
        consistency=[_consistency_study(lab, runs) for runs in lab.studies(RunPurpose.CONSISTENCY)],
        order=[_order_study(lab, runs) for runs in lab.studies(RunPurpose.ORDER_PROBE)],
        length=[_length_study(lab, runs) for runs in lab.studies(RunPurpose.LENGTH_PROBE)],
        length_regression=_length_regression(lab),
        citations=await _citation_accuracy(session, lab),
        agreement=await _agreement(session, lab),
        fairness=await _fairness(session, lab.campaign),
        retrieval_benchmark=retrieval_benchmark(),
    )


async def summary(s: Scope, campaign_id: uuid.UUID) -> EvaluationSummary:
    """GET /campaigns/{id}/evaluation: every study's results and the standing measures."""
    campaign = await _campaign(s, campaign_id, VIEW_STATES, "open the evaluation lab")
    return await _build_summary(s.session, await _load_lab(s.session, campaign))


# =============================================================================
# Citation audit
# =============================================================================
async def citation_sample(s: Scope, campaign_id: uuid.UUID, size: int) -> CitationSample:
    """A seeded random sample of verified citations from the official run. The run's own
    seed shuffles the ids, so the sample is the same on every visit and a larger size
    only extends it - audit progress never jumps around (NFR13)."""
    campaign = await _campaign(s, campaign_id, VIEW_STATES, "audit citations")
    run = await _official_run(s.session, campaign.id)
    if run is None:
        raise InvalidState(
            "Run the official AI Judge first: the audit samples its verified citations.", code="NO_OFFICIAL_RUN"
        )
    ids = list(
        (
            await s.session.execute(
                select(JudgeScore.id)
                .where(
                    JudgeScore.run_id == run.id,
                    JudgeScore.probe_variant_id.is_(None),
                    JudgeScore.status == ScoreStatus.VERIFIED.value,
                )
                .order_by(JudgeScore.id)
            )
        ).scalars()
    )
    random.Random(run.random_seed).shuffle(ids)
    chosen = ids[:size]
    rows = (
        await s.session.execute(
            select(JudgeScore, Team.code, RubricCriterion.code, RubricCriterion.title)
            .join(Team, Team.id == JudgeScore.team_id)
            .join(RubricCriterion, RubricCriterion.id == JudgeScore.criterion_id)
            .where(JudgeScore.id.in_(chosen))
        )
    ).all()
    texts = dict(
        (
            await s.session.execute(
                select(Submission.id, Submission.proposal_text).where(Submission.id.in_({r[0].submission_id for r in rows}))
            )
        ).all()
    )
    verdicts = {
        a.score_id: a
        for a in (
            await s.session.execute(
                select(CitationAudit).where(CitationAudit.score_id.in_(chosen), CitationAudit.auditor_id == s.user.id)
            )
        ).scalars()
    }
    position = {score_id: i for i, score_id in enumerate(chosen)}
    items = [
        CitationSampleItem(
            score_id=score.id,
            team_code=team_code,
            criterion_code=code,
            criterion_title=title,
            score=float(score.score),
            max_score=float(score.max_score),
            rubric_quote=score.rubric_quote or "",
            proposal_quote=score.proposal_quote or "",
            context=context_snippet(texts.get(score.submission_id) or "", score.char_start or 0, score.char_end or 0),
            verdict=verdicts[score.id].verdict if score.id in verdicts else None,
            note=verdicts[score.id].note if score.id in verdicts else None,
        )
        for score, team_code, code, title in sorted(rows, key=lambda r: position[r[0].id])
    ]
    return CitationSample(
        run_id=run.id,
        seed=run.random_seed,
        size=len(items),
        total_verified=len(ids),
        audited=sum((await _audit_counts(s.session, run.id)).values()),
        items=items,
    )


async def audit_citation(s: Scope, score_id: uuid.UUID, body: CitationAuditRequest) -> CitationAuditOut:
    """POST /judge-scores/{id}/citation-audit: does the quoted evidence really support the
    score? One verdict per auditor and score; a second verdict replaces the first (the
    audit log keeps the history)."""
    score = await s.session.get(JudgeScore, score_id)
    if score is None:
        raise NotFound("That judge score does not exist or you do not have access to it.")
    campaign = await load_campaign(s, score.campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, RECORD_STATES, "record a citation audit")
    if score.status != ScoreStatus.VERIFIED:
        raise InvalidState(
            "Only verified citations can be audited. An escalated score has no quotation to check.", code="NOT_VERIFIED"
        )
    statement = (
        pg_insert(CitationAudit)
        .values(
            id=uuid.uuid4(),
            score_id=score.id,
            campaign_id=campaign.id,
            owner_lecturer_id=campaign.owner_lecturer_id,
            auditor_id=s.user.id,
            verdict=body.verdict,
            note=body.note,
        )
        # The table has no updated_at: created_at becomes the time of the latest verdict.
        .on_conflict_do_update(
            index_elements=[CitationAudit.score_id, CitationAudit.auditor_id],
            set_={"verdict": body.verdict, "note": body.note, "created_at": func.now()},
        )
        .returning(CitationAudit.created_at)
    )
    audited_at = (await s.session.execute(statement)).scalar_one()
    await audit.record(
        s.session,
        s.ctx,
        "evaluation.citation_audited",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="judge_score",
        entity_id=score.id,
        payload={"verdict": body.verdict, "run_id": str(score.run_id)},
        ip=s.ip,
    )
    await s.session.flush()
    return CitationAuditOut(score_id=score.id, verdict=body.verdict, note=body.note, audited_at=audited_at)


# =============================================================================
# Blind marking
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
            select(func.count())
            .select_from(LecturerMark)
            .where(LecturerMark.campaign_id == campaign_id, LecturerMark.marked_by == s.user.id)
        )
        or 0
    )


async def blind_marking(s: Scope, campaign_id: uuid.UUID) -> BlindMarking:
    """GET /campaigns/{id}/evaluation/blind-marking: the proposals and criteria WITHOUT any
    AI score, quote or team name, so the lecturer's marks are independent of the Judge."""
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
                submission_id=sub.id,
                label=f"Proposal {i}",
                word_count=sub.proposal_word_count,
                proposal_text=sub.proposal_text or "",
                marks=marks.get(sub.id, []),
            )
            for i, sub in enumerate(submissions, start=1)
        ],
        marked_items=await _marked_count(s, campaign.id),
        total_items=len(submissions) * len(criteria),
    )


async def save_marks(s: Scope, campaign_id: uuid.UUID, body: MarksRequest) -> MarksSaved:
    """PUT /campaigns/{id}/evaluation/marks: save (or correct) blind marks in one batch.
    Every mark is checked before anything is written, so a bad row changes nothing."""
    campaign = await _campaign(s, campaign_id, RECORD_STATES, "save blind marks")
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
            raise _invalid(
                f"The score for {criterion.code} must be between 0 and {float(criterion.max_score):g}.", f"{where}.score"
            )
    statement = pg_insert(LecturerMark).values(
        [
            {
                "id": uuid.uuid4(),
                "campaign_id": campaign.id,
                "owner_lecturer_id": campaign.owner_lecturer_id,
                "submission_id": m.submission_id,
                "criterion_id": m.criterion_id,
                "score": m.score,
                "note": m.note,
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
        s.session,
        s.ctx,
        "evaluation.marks_saved",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="campaign",
        entity_id=campaign.id,
        payload={"marks": len(body.marks)},
        ip=s.ip,
    )
    await s.session.flush()
    return MarksSaved(
        saved=len(body.marks), marked_items=await _marked_count(s, campaign.id), total_items=len(submissions) * len(criteria)
    )


# =============================================================================
# Export (CSV + JSON in one zip)
# =============================================================================
def _cell(value: Any) -> Any:
    """Numbers stay numbers; text that a spreadsheet would run as a formula gets a leading
    apostrophe (OWASP CSV injection) - team names and notes come from users."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float | Decimal):
        return value
    if isinstance(value, list | dict):
        value = json.dumps(value)
    cell = str(value)
    return "'" + cell if cell.startswith(_FORMULA_START) else cell


def _csv(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows([_cell(v) for v in row] for row in rows)
    return buffer.getvalue()


def _scores_csv(lab: _Lab) -> str:
    codes = {c.id: c.code for c in lab.criteria.values()}
    runs = {run.id: run for run in lab.runs}
    rows = []
    for run_id, score_rows in lab.scores.items():
        run = runs[run_id]
        for r in score_rows:
            variant = lab.variants.get(r.probe_variant_id) if r.probe_variant_id else None
            team = lab.teams.get(r.team_id)
            rows.append([
                run.id, run.purpose, run.study_id, run.condition_label, run.run_index, team.code if team else None,
                r.submission_id, r.probe_variant_id, variant.kind if variant else None, codes.get(r.criterion_id),
                r.status, r.score, r.max_score, r.attempts, r.position_in_batch, r.criterion_position, r.flags, r.latency_ms,
            ])
    header = [
        "run_id", "purpose", "study_id", "condition", "run_index", "team_code", "submission_id", "probe_variant_id",
        "variant_kind", "criterion_code", "status", "score", "max_score", "attempts", "position_in_batch",
        "criterion_position", "flags", "latency_ms",
    ]
    return _csv(header, rows)


def _study_csvs(report: EvaluationSummary) -> dict[str, str]:
    consistency = _csv(
        ["study_id", "condition", "temperature", "temperature_applied", "completed_runs", "criterion_code", "items",
         "band_width", "mean_sd", "share_beyond_one_band", "icc", "icc_note", "passes_nfr4"],
        (
            [st.study_id, cond.label, cond.temperature, cond.temperature_applied, cond.completed_runs, c.code, c.items,
             c.band_width, c.mean_sd, c.share_beyond_one_band, c.icc.value, c.icc.note, c.passes_nfr4]
            for st in report.consistency for cond in st.conditions for c in cond.criteria
        ),
    )
    order = _csv(
        ["study_id", "completed_runs", "distinct_orders", "n", "rho", "p", "within_task_rho", "within_task_p", "note"],
        (
            [st.study_id, st.completed_runs, st.distinct_orders, st.position_vs_score.n, st.position_vs_score.value,
             st.position_vs_score.p_value, st.position_vs_deviation.value, st.position_vs_deviation.p_value, st.note]
            for st in report.order
        ),
    )
    length = _csv(
        ["study_id", "team_code", "variant_kind", "word_count", "ai_score", "verified", "escalated"],
        ([st.study_id, st.team_code, v.kind, v.word_count, v.ai_score, v.verified, v.escalated]
         for st in report.length for v in st.variants),
    )
    fairness = _csv(
        ["dimension", "group", "teams", "mean_rubric_score", "mean_funding", "note"],
        ([g.dimension, g.group, g.teams, g.mean_rubric_score, g.mean_funding, g.note] for g in report.fairness.groups),
    )
    return {"consistency.csv": consistency, "order.csv": order, "length.csv": length, "fairness.csv": fairness}


async def _citations_csv(session: AsyncSession, lab: _Lab) -> str:
    codes = {c.id: c.code for c in lab.criteria.values()}
    rows = await session.execute(
        select(CitationAudit, JudgeScore)
        .join(JudgeScore, JudgeScore.id == CitationAudit.score_id)
        .where(CitationAudit.campaign_id == lab.campaign.id)
        .order_by(CitationAudit.created_at)
    )
    return _csv(
        ["score_id", "run_id", "team_code", "criterion_code", "score", "max_score", "rubric_quote", "proposal_quote",
         "verdict", "note", "audited_at"],
        (
            [js.id, js.run_id, lab.teams[js.team_id].code if js.team_id in lab.teams else None, codes.get(js.criterion_id),
             js.score, js.max_score, js.rubric_quote, js.proposal_quote, ca.verdict, ca.note, ca.created_at.isoformat()]
            for ca, js in rows.all()
        ),
    )


async def _agreement_csv(session: AsyncSession, lab: _Lab) -> str:
    return _csv(
        ["submission_id", "criterion_code", "max_score", "lecturer_score", "ai_score", "lecturer_band", "ai_band"],
        (
            [p.submission_id, p.criterion.code, p.criterion.max_score, p.lecturer, p.ai,
             _band_index(p.lecturer, p.criterion), _band_index(p.ai, p.criterion)]
            for p in _pairs(lab, await _marks(session, lab.campaign))
        ),
    )


async def _overrides_csv(session: AsyncSession, lab: _Lab) -> str:
    codes = {c.id: c.code for c in lab.criteria.values()}
    rows = await session.execute(
        select(ScoreOverride, JudgeScore.criterion_id)
        .join(JudgeScore, JudgeScore.id == ScoreOverride.score_id)
        .where(ScoreOverride.campaign_id == lab.campaign.id)
        .order_by(ScoreOverride.created_at, ScoreOverride.id)
    )
    return _csv(
        ["created_at", "run_id", "score_id", "team_code", "criterion_code", "previous_score", "new_score",
         "reason_category", "reason_text"],
        (
            [o.created_at.isoformat(), o.run_id, o.score_id, lab.teams[o.team_id].code if o.team_id in lab.teams else None,
             codes.get(criterion_id), o.previous_score, o.new_score, o.reason_category, o.reason_text]
            for o, criterion_id in rows.all()
        ),
    )


def _export_name(campaign: Campaign) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", campaign.title.lower()).strip("-")[:40] or "campaign"
    return f"pitchfund-evaluation-{slug}-{datetime.now(UTC):%Y%m%d}.zip"


async def export_zip(s: Scope, campaign_id: uuid.UUID) -> tuple[bytes, str]:
    """GET /campaigns/{id}/evaluation/export.zip: everything behind the lab page as CSV
    (one file per study type) plus report.json, for the dissertation's evaluation chapter.
    Fairness is exported as group aggregates only - never per-team labels (NFR6)."""
    campaign = await _campaign(s, campaign_id, VIEW_STATES, "export the evaluation data")
    lab = await _load_lab(s.session, campaign)
    report = await _build_summary(s.session, lab)
    files = {
        "scores.csv": _scores_csv(lab),
        **_study_csvs(report),
        "citations.csv": await _citations_csv(s.session, lab),
        "agreement.csv": await _agreement_csv(s.session, lab),
        "overrides.csv": await _overrides_csv(s.session, lab),
        "report.json": report.model_dump_json(indent=2),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue(), _export_name(campaign)
