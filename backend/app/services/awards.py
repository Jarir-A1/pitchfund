"""Scorecards, overrides, award proposals, publication and published results
(SPEC 4.10; FR25-FR27, FR29, FR30; IR 3.6.1).

Award rows are PROPOSALS until a lecturer publishes them (FR29): the AI only suggests a
ranking, and every number behind it is shown with its evidence. History is never lost:
a new judging run or a revision supersedes the current rows (`superseded_at`) and writes
new ones, so earlier proposals and published results stay in the database.

Privacy (IR 3.6.1, SPEC 4.5): the results view is built in the viewer's own security
context. Row-level security already hides unpublished awards from participants and every
rubric score from investors; this module additionally never puts a score into an
investor's payload and shows a student only their own team's scorecard.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit, events
from app.core.context import Scope
from app.core.errors import AppError, InvalidState, NotFound
from app.db.enums import CampaignStatus, ProcessingStatus, RunPurpose, RunStatus, ScoreStatus, ScoringMode
from app.db.models import (
    Award,
    Campaign,
    JudgeRun,
    JudgeScore,
    LedgerEntry,
    Rubric,
    RubricCriterion,
    ScoreOverride,
    Submission,
    Team,
    User,
)
from app.schemas.awards import UnscoredReason, UnscoredTeam, UnscoredTeamsOut
from app.schemas.judging import (
    AwardsOut,
    AwardUpdate,
    BackedTeamResult,
    ContextSnippet,
    FailureEntry,
    FundingEntry,
    OverrideOut,
    OverrideRequest,
    OwnTeamResult,
    PodiumEntry,
    ProposalRow,
    PublishRequest,
    RankingEntry,
    ResultsOut,
    ReviseRequest,
    Scorecard,
    ScorecardCriterion,
)
from app.services import scoring
from app.services.access import (
    FINISHED_STATES,
    load_campaign,
    my_team,
    my_wallet,
    require_lecturer,
    require_status,
)
from app.services.funding import campaign_totals, funding_signal
from app.services.lifecycle import label as status_label
from app.services.lifecycle import lock_campaign
from app.services.rubric import confirmed_rubric
from app.services.visibility import (
    Viewer,
    funding_note,
    team_display_name,
    team_listed_for,
    viewer_from_scope,
)

RUN_ACTIVE_STATES: tuple[str, ...] = (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING_FOR_MODEL)
CONTEXT_RADIUS = 150  # characters each side of a quotation: about 300 characters of context
HIDDEN_TEAM_NAME = "A team (name withheld)"


def _dec(value: float | None, places: int) -> Decimal | None:
    return None if value is None else Decimal(str(scoring.round_half_up(value, places)))


def _num(value: Any) -> float | None:
    return None if value is None else float(value)


# =============================================================================
# Shared queries
# =============================================================================
async def active_official_run(session: AsyncSession, campaign_id: uuid.UUID) -> JudgeRun | None:
    """The official run that is queued, scoring or waiting for the model, if any."""
    return (
        await session.execute(
            select(JudgeRun)
            .where(
                JudgeRun.campaign_id == campaign_id,
                JudgeRun.purpose == RunPurpose.OFFICIAL.value,
                JudgeRun.status.in_([str(s) for s in RUN_ACTIVE_STATES]),
            )
            .order_by(JudgeRun.created_at.desc())
            .limit(1)
        )
    ).scalars().first()


async def current_awards(session: AsyncSession, campaign_id: uuid.UUID) -> list[Award]:
    """The current (not superseded) award rows, ordered for display."""
    rows = await session.execute(
        select(Award)
        .where(Award.campaign_id == campaign_id, Award.superseded_at.is_(None))
        .order_by(Award.ai_proposed_rank.asc().nulls_last(), Award.created_at)
    )
    return list(rows.scalars().all())


async def _active_teams(session: AsyncSession, campaign_id: uuid.UUID) -> list[Team]:
    rows = await session.execute(
        select(Team).where(Team.campaign_id == campaign_id, Team.removed_at.is_(None)).order_by(Team.code)
    )
    return list(rows.scalars().all())


async def _teams_by_id(session: AsyncSession, team_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Team]:
    if not team_ids:
        return {}
    rows = await session.execute(select(Team).where(Team.id.in_(list(team_ids))))
    return {t.id: t for t in rows.scalars().all()}


async def run_criteria(session: AsyncSession, run: JudgeRun | None, campaign_id: uuid.UUID) -> list[RubricCriterion]:
    """Criteria of the rubric the run scored against (recorded in the run, NFR13); the
    rubric in force when no run is given."""
    rubric_id = None
    if run is not None and run.retrieval_params.get("rubric_id"):
        rubric_id = uuid.UUID(str(run.retrieval_params["rubric_id"]))
    else:
        rubric: Rubric | None = await confirmed_rubric(session, campaign_id)
        rubric_id = rubric.id if rubric else None
    if rubric_id is None:
        return []
    rows = await session.execute(
        select(RubricCriterion).where(RubricCriterion.rubric_id == rubric_id).order_by(RubricCriterion.position)
    )
    return list(rows.scalars().all())


async def _run_scores(
    session: AsyncSession, run_id: uuid.UUID, team_id: uuid.UUID | None = None
) -> tuple[list[JudgeScore], dict[uuid.UUID, list[ScoreOverride]]]:
    """Official scores of a run (never probe variants) and their overrides, oldest first."""
    query = select(JudgeScore).where(JudgeScore.run_id == run_id, JudgeScore.probe_variant_id.is_(None))
    overrides_q = select(ScoreOverride).where(ScoreOverride.run_id == run_id)
    if team_id is not None:
        query = query.where(JudgeScore.team_id == team_id)
        overrides_q = overrides_q.where(ScoreOverride.team_id == team_id)
    scores = list((await session.execute(query)).scalars().all())
    overrides: dict[uuid.UUID, list[ScoreOverride]] = defaultdict(list)
    for override in (await session.execute(overrides_q.order_by(ScoreOverride.created_at, ScoreOverride.id))).scalars():
        overrides[override.score_id].append(override)
    return scores, overrides


def _effective(score: JudgeScore | None, overrides: dict[uuid.UUID, list[ScoreOverride]]) -> float | None:
    if score is None:
        return None
    return scoring.effective_score(score.status, score.score, [o.new_score for o in overrides.get(score.id, [])])


def _team_rubric_score(
    criteria: Sequence[RubricCriterion], scores: dict[uuid.UUID, JudgeScore], overrides: dict[uuid.UUID, list[ScoreOverride]]
) -> float | None:
    """R for one team. A team with no score rows had no processed proposal when the run
    started: there is nothing to assess, so it scores 0 rather than blocking publication.
    `unscored_teams()` lists those teams with the reason, so the 0 is never silent (B2)."""
    if not scores:
        return 0.0
    marks = [
        scoring.CriterionMark(float(c.weight), float(c.max_score), _effective(scores.get(c.id), overrides))
        for c in criteria
    ]
    return scoring.rubric_score(marks)


# =============================================================================
# Proposals (FR26, FR29)
# =============================================================================
async def _standings(session: AsyncSession, campaign: Campaign, run: JudgeRun) -> list[scoring.Standing]:
    teams = await _active_teams(session, campaign.id)
    criteria = await run_criteria(session, run, campaign.id)
    scores, overrides = await _run_scores(session, run.id)
    by_team: dict[uuid.UUID, dict[uuid.UUID, JudgeScore]] = defaultdict(dict)
    for score in scores:
        by_team[score.team_id][score.criterion_id] = score
    # FR15: wallets that backed too few teams can be excluded from the funding signal.
    funding = await funding_signal(
        session,
        campaign.id,
        min_distinct=campaign.min_distinct_allocations,
        exclude_incomplete=campaign.exclude_incomplete_wallets,
    )
    inputs = [
        scoring.TeamInput(team.id, team.code, _team_rubric_score(criteria, by_team.get(team.id, {}), overrides), funding.get(team.id, 0))
        for team in teams
    ]
    return scoring.compute_standings(
        inputs,
        mode=campaign.scoring_mode,
        rubric_weight=float(campaign.rubric_weight),
        funding_weight=float(campaign.funding_weight),
    )


def _apply(row: Award, standing: scoring.Standing, mode: str) -> None:
    row.scoring_mode = mode
    row.rubric_score = _dec(standing.rubric_score, 2)
    row.funding_total = standing.funding
    row.r_norm = _dec(standing.r_norm, 4)
    row.f_norm = _dec(standing.f_norm, 4)
    row.composite_score = _dec(standing.composite, 4)
    row.ai_proposed_rank = standing.rank
    row.ai_proposed_award = standing.award
    row.funding_prize_rank = standing.funding_prize_rank
    row.is_complete = standing.is_complete


def _new_row(campaign: Campaign, run_id: uuid.UUID | None, team_id: uuid.UUID) -> Award:
    return Award(
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        team_id=team_id,
        judge_run_id=run_id,
        scoring_mode=campaign.scoring_mode,
    )


async def propose_awards(session: AsyncSession, campaign: Campaign, run: JudgeRun) -> list[Award]:
    """Fresh proposals from a completed official run. Older current rows are superseded
    (kept as history); the AI proposal is the starting value of every final award."""
    standings = await _standings(session, campaign, run)
    await session.execute(
        update(Award)
        .where(Award.campaign_id == campaign.id, Award.superseded_at.is_(None))
        .values(superseded_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    rows = []
    for standing in standings:
        row = _new_row(campaign, run.id, standing.team_id)  # type: ignore[arg-type]
        _apply(row, standing, campaign.scoring_mode)
        row.final_award = standing.award
        rows.append(row)
    session.add_all(rows)
    await session.flush()
    return rows


async def refresh_proposals(session: AsyncSession, campaign: Campaign) -> list[Award]:
    """Recompute the current proposals in place after an override or a settings change
    (scoring settings may change during review). Lecturer decisions are kept
    (scoring.carry_over_awards). Unchanged values cause no UPDATE."""
    rows = await current_awards(session, campaign.id)
    if not rows or rows[0].judge_run_id is None:
        return rows
    run = await session.get(JudgeRun, rows[0].judge_run_id)
    if run is None:
        return rows
    standings = await _standings(session, campaign, run)
    previous = {r.team_id: (r.final_award, r.ai_proposed_award, r.adjustment_note is not None) for r in rows}
    finals = scoring.carry_over_awards(previous, {s.team_id: s.award for s in standings})
    by_team = {r.team_id: r for r in rows}
    for standing in standings:
        row = by_team.get(standing.team_id)  # type: ignore[call-overload]
        if row is None:
            row = _new_row(campaign, run.id, standing.team_id)  # type: ignore[arg-type]
            session.add(row)
            rows.append(row)
        _apply(row, standing, campaign.scoring_mode)
        row.final_award = finals[standing.team_id]
    await session.flush()
    return await current_awards(session, campaign.id)


async def _review_facts(session: AsyncSession, run_id: uuid.UUID | None) -> tuple[dict[uuid.UUID, int], set[uuid.UUID]]:
    """Per team: escalated criteria still unmarked, and which teams have any score row."""
    if run_id is None:
        return {}, set()
    has_override = select(ScoreOverride.id).where(ScoreOverride.score_id == JudgeScore.id).exists()
    rows = await session.execute(
        select(
            JudgeScore.team_id,
            func.count().filter(JudgeScore.status == ScoreStatus.ESCALATED.value, ~has_override).label("open"),
        )
        .where(JudgeScore.run_id == run_id, JudgeScore.probe_variant_id.is_(None))
        .group_by(JudgeScore.team_id)
    )
    open_counts: dict[uuid.UUID, int] = {}
    scored: set[uuid.UUID] = set()
    for row in rows.all():
        scored.add(row.team_id)
        open_counts[row.team_id] = int(row.open)
    return open_counts, scored


async def proposal_rows(session: AsyncSession, rows: Sequence[Award]) -> list[ProposalRow]:
    teams = await _teams_by_id(session, [r.team_id for r in rows])
    open_counts, scored = await _review_facts(session, rows[0].judge_run_id if rows else None)
    out = []
    for r in rows:
        team = teams.get(r.team_id)
        out.append(
            ProposalRow(
                award_id=r.id,
                team_id=r.team_id,
                team_name=team.name if team else "Removed team",
                team_code=team.code if team else "",
                judge_run_id=r.judge_run_id,
                scoring_mode=r.scoring_mode,
                rubric_score=_num(r.rubric_score),
                funding_total=r.funding_total,
                r_norm=_num(r.r_norm),
                f_norm=_num(r.f_norm),
                composite_score=_num(r.composite_score),
                ai_proposed_rank=r.ai_proposed_rank,
                ai_proposed_award=r.ai_proposed_award,  # type: ignore[arg-type]
                funding_prize_rank=r.funding_prize_rank,
                final_rank=r.final_rank,
                final_award=r.final_award,  # type: ignore[arg-type]
                adjustment_note=r.adjustment_note,
                is_complete=r.is_complete,
                no_submission=r.team_id not in scored,
                escalations=open_counts.get(r.team_id, 0),
                confirmed_at=r.confirmed_at,
                published_at=r.published_at,
            )
        )
    return out


async def publish_problems(session: AsyncSession, campaign: Campaign, rows: Sequence[Award]) -> list[str]:
    """Everything that stops publication, in plain English (SPEC 4.1, 4.10)."""
    problems: list[str] = []
    if campaign.status != CampaignStatus.REVIEW:
        problems.append("Start the review before publishing results.")
    if not rows:
        return [*problems, "Run the AI Judge so there are award proposals to confirm."]
    run = await session.get(JudgeRun, rows[0].judge_run_id) if rows[0].judge_run_id else None
    if run is None or run.status != RunStatus.COMPLETED or run.is_stale:
        problems.append("The award proposals come from a judging run that is out of date. Run the AI Judge again.")
    if await active_official_run(session, campaign.id) is not None:
        problems.append("A judging run is still in progress. Wait for it to finish, or cancel it, before publishing.")
    incomplete = [r.team_id for r in rows if not r.is_complete]
    if incomplete:
        teams = await _teams_by_id(session, incomplete)
        codes = ", ".join(sorted(teams[t].code for t in incomplete if t in teams)) or f"{len(incomplete)} teams"
        problems.append(
            f"Mark the escalated criteria of {codes} first: every team needs a complete rubric score."
        )
    return problems


# Why a team has no score in the run behind the proposals (B2), by its current submission.
_UNSCORED_MESSAGES: dict[str, str] = {
    "no_proposal": "{team} had not uploaded a proposal, so its rubric score counts as 0.",
    "proposal_processing": (
        "{team}'s proposal was still being processed when the AI Judge ran, so its rubric score counts as 0. "
        "Run the AI Judge again once the proposal is ready."
    ),
    "proposal_failed": (
        "{team}'s proposal file could not be read, so there was nothing to score and its rubric score counts as 0."
    ),
    "not_in_run": (
        "{team}'s proposal became ready after this judging run started, so the run did not score it and its rubric "
        "score counts as 0. Run the AI Judge again to include it."
    ),
    "not_scored": (
        "The AI Judge stored no score for {team}'s proposal, so its rubric score counts as 0. Run the AI Judge again."
    ),
}


def _unscored_reason(in_run: bool, proposal_status: str | None) -> UnscoredReason:
    if in_run:
        return "not_scored"
    if proposal_status == ProcessingStatus.PROCESSING:
        return "proposal_processing"
    if proposal_status == ProcessingStatus.FAILED:
        return "proposal_failed"
    if proposal_status == ProcessingStatus.READY:
        return "not_in_run"
    return "no_proposal"


async def unscored_teams(session: AsyncSession, rows: Sequence[Award]) -> list[UnscoredTeam]:
    """Teams of the current proposals that have NO score in the proposals' run (B2).

    Their rubric score stays 0 - nothing was assessed - but a 0 hidden in a ranking is easy
    to miss, so the lecturer gets this list, with the reason, before publishing."""
    if not rows:
        return []
    run_id = rows[0].judge_run_id
    _, scored = await _review_facts(session, run_id)
    missing = [r.team_id for r in rows if r.team_id not in scored]
    if not missing:
        return []
    run = await session.get(JudgeRun, run_id) if run_id else None
    run_submissions = [uuid.UUID(str(i)) for i in (run.submission_order if run else [])]
    in_run: set[uuid.UUID] = set()
    if run_submissions:
        in_run = set(
            (await session.execute(select(Submission.team_id).where(Submission.id.in_(run_submissions)))).scalars()
        )
    status_of = {
        row.team_id: row.proposal_status
        for row in (
            await session.execute(
                select(Submission.team_id, Submission.proposal_status).where(
                    Submission.team_id.in_(missing), Submission.is_current.is_(True)
                )
            )
        ).all()
    }
    teams = await _teams_by_id(session, missing)
    out: list[UnscoredTeam] = []
    for team_id in missing:
        team = teams.get(team_id)
        reason = _unscored_reason(team_id in in_run, status_of.get(team_id))
        name = team.name if team else "Removed team"
        out.append(
            UnscoredTeam(
                team_id=team_id,
                team_name=name,
                team_code=team.code if team else "",
                reason=reason,
                message=_UNSCORED_MESSAGES[reason].format(team=name),
            )
        )
    return sorted(out, key=lambda t: t.team_code)


async def unscored_teams_view(s: Scope, campaign_id: uuid.UUID) -> UnscoredTeamsOut:
    """GET /campaigns/{id}/awards/unscored (lecturer)."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    rows = await current_awards(s.session, campaign.id)
    return UnscoredTeamsOut(
        campaign_id=campaign.id,
        judge_run_id=rows[0].judge_run_id if rows else None,
        unscored_teams=await unscored_teams(s.session, rows),
    )


async def awards_out(session: AsyncSession, campaign: Campaign) -> AwardsOut:
    rows = await current_awards(session, campaign.id)
    return AwardsOut(
        campaign_id=campaign.id,
        campaign_status=campaign.status,
        published_at=campaign.published_at,
        rows=await proposal_rows(session, rows),
        unscored_teams=await unscored_teams(session, rows),  # informational, never blocks publishing
    )


# =============================================================================
# Scorecards (FR23, FR30)
# =============================================================================
def context_snippet(text: str, start: int, end: int, radius: int = CONTEXT_RADIUS) -> ContextSnippet:
    """About `radius` characters either side of text[start:end], trimmed to whole words."""
    low, high = max(0, start - radius), min(len(text), end + radius)
    if low > 0:
        space = text.find(" ", low, start)
        if space != -1:
            low = space + 1
    if high < len(text):
        space = text.rfind(" ", end, high)
        if space != -1:
            high = space
    return ContextSnippet(text=text[low:high], source_start=low, quote_start=start - low, quote_end=end - low)


def _failures(log: Sequence[dict[str, Any]]) -> list[FailureEntry]:
    return [
        FailureEntry(attempt=e.get("attempt"), reason=e.get("reason"), message=str(e.get("message") or ""))
        for e in log
        if isinstance(e, dict)
    ]


async def scorecard(
    session: AsyncSession, campaign: Campaign, team: Team, run: JudgeRun | None, *, lecturer: bool
) -> Scorecard:
    """One team's criterion-by-criterion evidence. Students (after publication) see the
    scores, quotations and context; the failure log, review flags and the lecturer's
    override reasons are for the lecturer only."""
    criteria = await run_criteria(session, run, campaign.id)
    scores: dict[uuid.UUID, JudgeScore] = {}
    overrides: dict[uuid.UUID, list[ScoreOverride]] = {}
    if run is not None:
        rows, overrides = await _run_scores(session, run.id, team.id)
        scores = {s.criterion_id: s for s in rows}
    submission = await session.get(Submission, next(iter(scores.values())).submission_id) if scores else None
    proposal_text = (submission.proposal_text or "") if submission else ""
    authors: dict[uuid.UUID, str] = {}
    if lecturer and overrides:
        ids = {o.created_by for items in overrides.values() for o in items}
        authors = {u.id: u.full_name for u in (await session.execute(select(User).where(User.id.in_(ids)))).scalars()}

    items: list[ScorecardCriterion] = []
    for c in criteria:
        score = scores.get(c.id)
        history = overrides.get(score.id, []) if score else []
        context = None
        if score is not None and score.char_start is not None and score.char_end is not None and proposal_text:
            context = context_snippet(proposal_text, score.char_start, score.char_end)
        items.append(
            ScorecardCriterion(
                score_id=score.id if score else None,
                criterion_id=c.id,
                code=c.code,
                title=c.title,
                max_score=float(c.max_score),
                weight=float(c.weight),
                status=score.status if score else "not_scored",  # type: ignore[arg-type]
                ai_score=_num(score.score) if score else None,
                effective_score=_effective(score, overrides),
                overridden=bool(history),
                rubric_quote=score.rubric_quote if score else None,
                rubric_char_start=score.rubric_char_start if score else None,
                rubric_char_end=score.rubric_char_end if score else None,
                proposal_quote=score.proposal_quote if score else None,
                char_start=score.char_start if score else None,
                char_end=score.char_end if score else None,
                context=context,
                attempts=score.attempts if score else 0,
                failure_log=_failures(score.failure_log) if (score and lecturer) else [],
                flags=[str(f) for f in score.flags] if (score and lecturer) else [],
                overrides=[
                    OverrideOut(
                        id=o.id,
                        previous_score=_num(o.previous_score),
                        new_score=float(o.new_score),
                        reason_category=o.reason_category,
                        reason_text=o.reason_text if lecturer else None,
                        created_by_name=authors.get(o.created_by) if lecturer else None,
                        created_at=o.created_at,
                    )
                    for o in history
                ],
            )
        )
    r = _team_rubric_score(criteria, scores, overrides) if criteria else None
    return Scorecard(
        team_id=team.id,
        team_name=team.name,
        team_code=team.code,
        run_id=run.id if run else None,
        run_is_stale=bool(run.is_stale) if run else False,
        submission_id=submission.id if submission else None,
        submission_version=submission.version_no if submission else None,
        rubric_score=r,
        is_complete=r is not None,
        criteria=items,
    )


async def lecturer_scorecard(s: Scope, campaign_id: uuid.UUID, team_id: uuid.UUID, run_id: uuid.UUID | None) -> Scorecard:
    """The lecturer's evidence view for one team: the run behind the current proposals by
    default, or any run of the campaign when `run_id` is given."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    team = await s.session.get(Team, team_id)
    if team is None or team.campaign_id != campaign.id:
        raise NotFound("That team does not exist in this campaign.")
    run = await _scorecard_run(s.session, campaign.id, run_id)
    return await scorecard(s.session, campaign, team, run, lecturer=True)


async def _scorecard_run(session: AsyncSession, campaign_id: uuid.UUID, run_id: uuid.UUID | None) -> JudgeRun:
    if run_id is not None:
        run = await session.get(JudgeRun, run_id)
        if run is None or run.campaign_id != campaign_id:
            raise NotFound("That judging run does not exist in this campaign.")
        return run
    rows = await current_awards(session, campaign_id)
    run = await session.get(JudgeRun, rows[0].judge_run_id) if rows and rows[0].judge_run_id else None
    if run is None:
        run = (
            await session.execute(
                select(JudgeRun)
                .where(
                    JudgeRun.campaign_id == campaign_id,
                    JudgeRun.purpose == RunPurpose.OFFICIAL.value,
                    JudgeRun.status == RunStatus.COMPLETED.value,
                )
                .order_by(JudgeRun.finished_at.desc().nulls_last())
                .limit(1)
            )
        ).scalars().first()
    if run is None:
        raise InvalidState("The AI Judge has not finished scoring this campaign yet.", code="NO_RUN")
    return run


# =============================================================================
# Overrides (FR30)
# =============================================================================
def _override_error(message: str, field: str) -> AppError:
    return AppError(message, code="VALIDATION_ERROR", field=field, status_code=422)


async def override_score(s: Scope, score_id: uuid.UUID, body: OverrideRequest) -> Scorecard:
    """Record the lecturer's own mark for one criterion (FR30). Overrides are append-only:
    the newest counts and the earlier ones stay visible as history."""
    score = await s.session.get(JudgeScore, score_id)
    if score is None:
        raise NotFound("That score does not exist or you do not have access to it.")
    campaign = await lock_campaign(s, score.campaign_id)  # serialises award changes per campaign
    require_lecturer(s, campaign)
    require_status(campaign, (CampaignStatus.REVIEW,), "change a score")
    if score.probe_variant_id is not None:
        raise InvalidState("Scores from evaluation probes cannot be overridden.", code="NOT_OFFICIAL")
    rows = await current_awards(s.session, campaign.id)
    if not rows or rows[0].judge_run_id != score.run_id:
        raise InvalidState(
            "This score belongs to a judging run that is not used for the awards. Open the current scorecard instead.",
            code="NOT_CURRENT_RUN",
        )
    max_score = float(score.max_score)
    if body.new_score > max_score:
        raise _override_error(f"The score must be between 0 and {max_score:g}.", "new_score")
    escalated = score.status == ScoreStatus.ESCALATED
    if escalated and body.reason_category != "escalated_manual_mark":
        raise _override_error(
            "The AI Judge escalated this criterion, so this is your own mark: choose the reason 'escalated_manual_mark'.",
            "reason_category",
        )
    if not escalated and body.reason_category == "escalated_manual_mark":
        raise _override_error(
            "Use 'escalated_manual_mark' only for criteria the AI Judge escalated to you.", "reason_category"
        )

    _, history = await _run_scores(s.session, score.run_id, score.team_id)
    previous = _effective(score, history)
    override = ScoreOverride(
        score_id=score.id,
        run_id=score.run_id,
        team_id=score.team_id,
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        previous_score=_dec(previous, 2),
        new_score=Decimal(str(body.new_score)),
        reason_category=body.reason_category,
        reason_text=body.reason_text,
        created_by=s.user.id,
    )
    s.session.add(override)
    await s.session.flush()
    criterion = await s.session.get(RubricCriterion, score.criterion_id)
    await audit.record(
        s.session,
        s.ctx,
        "score.overridden",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="judge_score",
        entity_id=score.id,
        payload={
            "team_id": score.team_id,
            "criterion": criterion.code if criterion else None,
            "previous_score": previous,
            "new_score": body.new_score,
            "reason_category": body.reason_category,
            "reason_text": body.reason_text,
        },
        ip=s.ip,
    )
    await refresh_proposals(s.session, campaign)
    team = await s.session.get(Team, score.team_id)
    run = await s.session.get(JudgeRun, score.run_id)
    return await scorecard(s.session, campaign, team, run, lecturer=True)  # type: ignore[arg-type]


# =============================================================================
# Award decisions, publication and revision (FR29)
# =============================================================================
async def change_award(s: Scope, campaign_id: uuid.UUID, team_id: uuid.UUID, body: AwardUpdate) -> AwardsOut:
    """Set a team's final award. An award has one holder, so moving it takes it from the
    team that held it (SPEC 4.10)."""
    campaign = await lock_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, (CampaignStatus.REVIEW,), "change awards")
    rows = await current_awards(s.session, campaign.id)
    row = next((r for r in rows if r.team_id == team_id), None)
    if row is None:
        raise NotFound("This team has no award proposal yet. Run the AI Judge first.", code="NO_PROPOSAL")
    if body.final_award == scoring.FUNDING_PRIZE and campaign.scoring_mode != ScoringMode.SEPARATE_PRIZE:
        raise AppError(
            "The funding prize exists only when the campaign uses separate-prize scoring.",
            code="INVALID_AWARD",
            field="final_award",
            status_code=422,
        )
    previous_holder = next((r for r in rows if r is not row and body.final_award and r.final_award == body.final_award), None)
    if previous_holder is not None:
        previous_holder.final_award = None
    old = row.final_award
    row.final_award = body.final_award
    row.adjustment_note = body.adjustment_note
    await s.session.flush()
    teams = await _teams_by_id(s.session, [r.team_id for r in rows])
    await audit.record(
        s.session,
        s.ctx,
        "award.changed",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="award",
        entity_id=row.id,
        payload={
            "team": teams[team_id].code if team_id in teams else str(team_id),
            "from": old,
            "to": body.final_award,
            "taken_from": teams[previous_holder.team_id].code if previous_holder and previous_holder.team_id in teams else None,
            "ai_proposed": row.ai_proposed_award,
            "note": body.adjustment_note,
        },
        ip=s.ip,
    )
    return await awards_out(s.session, campaign)


async def publish_results(s: Scope, campaign_id: uuid.UUID, body: PublishRequest) -> AwardsOut:
    """review -> published: the lecturer confirms every award (FR29). The database refuses
    a published row without confirmed_by, so the confirmation is not optional."""
    campaign = await lock_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, (CampaignStatus.REVIEW,), "publish results")
    if not body.acknowledge_integrity:
        raise AppError(
            "Confirm that you have read the integrity report before publishing (reciprocal investment and flagged evidence).",
            code="ACKNOWLEDGEMENT_REQUIRED",
            field="acknowledge_integrity",
            status_code=422,
        )
    rows = await refresh_proposals(s.session, campaign)  # publish numbers for the CURRENT settings
    problems = await publish_problems(s.session, campaign, rows)
    if problems:
        raise InvalidState(
            "Results cannot be published yet. " + " ".join(problems),
            code="PUBLISH_BLOCKED",
            details={"problems": problems},
        )
    teams = await _teams_by_id(s.session, [r.team_id for r in rows])
    ranks = scoring.final_ranking(
        (r.team_id, r.final_award, r.ai_proposed_rank, teams[r.team_id].code if r.team_id in teams else "") for r in rows
    )
    now = datetime.now(UTC)
    for r in rows:
        r.confirmed_by, r.confirmed_at, r.published_at, r.final_rank = s.user.id, now, now, ranks[r.team_id]
    campaign.status = CampaignStatus.PUBLISHED.value
    campaign.published_at = now
    await s.session.flush()  # the lifecycle trigger re-checks review -> published here

    awards = sorted(
        ({"team": teams[r.team_id].code, "award": r.final_award, "ai_proposed": r.ai_proposed_award} for r in rows if r.final_award),
        key=lambda a: scoring.AWARD_ORDER.index(a["award"]),
    )
    common = {"owner_lecturer_id": campaign.owner_lecturer_id, "campaign_id": campaign.id, "ip": s.ip}
    await audit.record(
        s.session, s.ctx, "award.published", entity_type="campaign", entity_id=campaign.id,
        payload={"judge_run_id": rows[0].judge_run_id, "awards": awards, "acknowledge_integrity": True}, **common,
    )
    await audit.record(
        s.session, s.ctx, "campaign.transition", entity_type="campaign", entity_id=campaign.id,
        payload={"from": CampaignStatus.REVIEW.value, "to": CampaignStatus.PUBLISHED.value, "reason": "Results published"},
        **common,
    )
    await _announce(s.session, campaign, CampaignStatus.REVIEW.value)
    return await awards_out(s.session, campaign)


async def revise_results(s: Scope, campaign_id: uuid.UUID, body: ReviseRequest) -> AwardsOut:
    """published -> review with a reason. The published rows are superseded and copied as
    new proposals, so the published version stays in the history (SPEC 4.10)."""
    campaign = await lock_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, (CampaignStatus.PUBLISHED,), "revise results")
    rows = await current_awards(s.session, campaign.id)
    now = datetime.now(UTC)
    copies = []
    for r in rows:
        r.superseded_at = now
        copy = _new_row(campaign, r.judge_run_id, r.team_id)
        for name in (
            "scoring_mode", "rubric_score", "funding_total", "r_norm", "f_norm", "composite_score", "ai_proposed_rank",
            "ai_proposed_award", "funding_prize_rank", "final_award", "is_complete", "adjustment_note",
        ):
            setattr(copy, name, getattr(r, name))
        copies.append(copy)
    await s.session.flush()
    s.session.add_all(copies)
    campaign.status = CampaignStatus.REVIEW.value
    campaign.review_started_at = now
    # B4: the results are no longer published. Row-level security treats a campaign as
    # published while published_at is set and the status is published OR archived, so a
    # campaign archived after a revision would otherwise show students their scores again,
    # including overrides made after the revision that were never published.
    campaign.published_at = None
    await s.session.flush()  # the lifecycle trigger re-checks published -> review here

    common = {"owner_lecturer_id": campaign.owner_lecturer_id, "campaign_id": campaign.id, "ip": s.ip}
    await audit.record(
        s.session, s.ctx, "award.revised", entity_type="campaign", entity_id=campaign.id,
        payload={"reason": body.reason, "superseded_rows": len(rows)}, **common,
    )
    await audit.record(
        s.session, s.ctx, "campaign.transition", entity_type="campaign", entity_id=campaign.id,
        payload={"from": CampaignStatus.PUBLISHED.value, "to": CampaignStatus.REVIEW.value, "reason": body.reason},
        **common,
    )
    await _announce(s.session, campaign, CampaignStatus.PUBLISHED.value)
    return await awards_out(s.session, campaign)


async def _announce(session: AsyncSession, campaign: Campaign, previous: str) -> None:
    await events.publish(
        session, campaign.id, "lifecycle", {"from": previous, "to": campaign.status, "status_label": status_label(campaign.status)}
    )
    await events.publish(
        session, campaign.id, "results", {"status": campaign.status, "published": campaign.status == CampaignStatus.PUBLISHED}
    )


# =============================================================================
# Published results (role-aware)
# =============================================================================
def _display(viewer: Viewer, campaign: Campaign, team: Team | None) -> tuple[uuid.UUID | None, str]:
    """Name a team as this viewer may see it: anonymised display (FR19) and teams in
    low-visibility mode hidden from investors (FR20)."""
    if team is None or not team_listed_for(viewer, team):
        return None, HIDDEN_TEAM_NAME
    return team.id, team_display_name(viewer, campaign, team)


async def _my_backing(s: Scope, campaign_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """Net V$ the viewer's own wallet has in each team (RLS: participants read only their
    own ledger rows)."""
    wallet = await my_wallet(s, campaign_id)
    if wallet is None:
        return {}
    net = func.sum(case((LedgerEntry.entry_type == "INVEST", LedgerEntry.amount), else_=-LedgerEntry.amount))
    rows = await s.session.execute(
        select(LedgerEntry.team_id, net.label("net")).where(LedgerEntry.wallet_id == wallet.id).group_by(LedgerEntry.team_id)
    )
    return {r.team_id: int(r.net) for r in rows.all() if r.net and r.net > 0}


async def results_view(s: Scope, campaign_id: uuid.UUID) -> ResultsOut:
    """GET /campaigns/{id}/results. Lecturer: everything. Student: the podium, their own
    team's scorecard and (if allowed) the ranking order without anyone else's scores.
    Investor: the podium, funding and the awards of the teams they backed - never a
    rubric or composite score (IR 3.6.1)."""
    campaign = await load_campaign(s, campaign_id)
    lecturer = s.user.role == "lecturer"
    if lecturer:
        require_lecturer(s, campaign)
    if campaign.status not in FINISHED_STATES or campaign.published_at is None:
        raise InvalidState("Results have not been published yet.", code="RESULTS_NOT_PUBLISHED")
    rows = [r for r in await current_awards(s.session, campaign.id) if r.published_at is not None]
    if not rows:
        raise InvalidState("Results have not been published yet.", code="RESULTS_NOT_PUBLISHED")

    viewer = viewer_from_scope(s)
    teams = await _teams_by_id(s.session, [r.team_id for r in rows])
    totals = await campaign_totals(s.session, campaign.id)  # FR17 visibility applied by the database
    award_of = {r.team_id: r.final_award for r in rows}

    podium = []
    for r in sorted((r for r in rows if r.final_award), key=lambda r: scoring.AWARD_ORDER.index(r.final_award)):
        team_id, name = _display(viewer, campaign, teams.get(r.team_id))
        podium.append(
            PodiumEntry(
                award=r.final_award,  # type: ignore[arg-type]
                team_id=team_id,
                display_name=name,
                is_own_team=viewer.owns(r.team_id),
                funding_total=totals.total_for(r.team_id) if (team_id and totals.visible) else None,
                rubric_score=_num(r.rubric_score) if lecturer else None,
                composite_score=_num(r.composite_score) if lecturer else None,
            )
        )

    ranking = None
    if lecturer or (viewer.role == "student" and campaign.show_ranking_to_participants):
        ranking = [
            RankingEntry(
                rank=r.final_rank,
                team_id=r.team_id,
                display_name=_display(viewer, campaign, teams.get(r.team_id))[1],
                is_own_team=viewer.owns(r.team_id),
                award=r.final_award,  # type: ignore[arg-type]
            )
            for r in sorted(rows, key=lambda r: r.final_rank or 10**9)
            if r.final_rank is not None
        ]

    own_team = None
    team = await my_team(s, campaign.id)
    if team is not None:
        own_row = next((r for r in rows if r.team_id == team.id), None)
        run = await s.session.get(JudgeRun, own_row.judge_run_id) if own_row and own_row.judge_run_id else None
        own_team = OwnTeamResult(
            team_id=team.id,
            team_name=team.name,
            award=own_row.final_award if own_row else None,  # type: ignore[arg-type]
            rank=own_row.final_rank if (own_row and campaign.show_ranking_to_participants) else None,
            scorecard=await scorecard(s.session, campaign, team, run, lecturer=False) if own_row else None,
        )

    backed = []
    if not lecturer:
        backing = await _my_backing(s, campaign.id)
        backing_teams = await _teams_by_id(s.session, list(backing))
        for team_id, amount in sorted(backing.items(), key=lambda kv: -kv[1]):
            shown_id, name = _display(viewer, campaign, backing_teams.get(team_id))
            backed.append(
                BackedTeamResult(team_id=shown_id, display_name=name, my_investment=amount, award=award_of.get(team_id) if shown_id else None)  # type: ignore[arg-type]
            )

    funding = None
    if viewer.role == "investor":
        listed = [t for t in await _active_teams(s.session, campaign.id) if team_listed_for(viewer, t)]
        funding = sorted(
            (
                FundingEntry(team_id=t.id, display_name=team_display_name(viewer, campaign, t), total=totals.total_for(t.id))
                for t in listed
            ),
            key=lambda f: (-(f.total or 0), f.display_name),
        )

    return ResultsOut(
        campaign_id=campaign.id,
        campaign_title=campaign.title,
        status=campaign.status,
        published_at=campaign.published_at,
        scoring_mode=campaign.scoring_mode,
        viewer_role=viewer.role,
        podium=podium,
        ranking=ranking,
        own_team=own_team,
        backed_teams=backed,
        funding=funding,
        funding_note=funding_note(campaign, totals.visible, totals.investments),
        rows=await proposal_rows(s.session, rows) if lecturer else None,
    )


__all__ = [
    "RUN_ACTIVE_STATES",
    "active_official_run",
    "unscored_teams",
    "unscored_teams_view",
    "awards_out",
    "change_award",
    "context_snippet",
    "current_awards",
    "lecturer_scorecard",
    "override_score",
    "proposal_rows",
    "propose_awards",
    "publish_problems",
    "publish_results",
    "refresh_proposals",
    "results_view",
    "revise_results",
    "run_criteria",
    "scorecard",
]
