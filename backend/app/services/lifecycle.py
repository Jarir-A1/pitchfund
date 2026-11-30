"""Campaign lifecycle (IR Figure 3, SPEC 4.1).

    draft -> open -> funding -> locked -> review -> published -> archived
    locked -> funding            "reopen investing": reason required, judge runs become stale
    any state except archived -> archived

Two moves are deliberately NOT made here:
    review -> published   only through the awards publish endpoint, which checks that every
                          score is complete and the lecturer confirmed the awards (FR29)
    published -> review   only through the awards revise endpoint, which keeps the published
                          version as history

The database trigger pf_campaign_lifecycle_guard enforces the same graph even if this code
had a bug. This module adds what the trigger cannot know: the preconditions (a confirmed
rubric and a brief before opening, no unconfirmed rubric version before investing, a valid
judging run before review), a reason for reopening,
plain-English explanations, the audit entry and the live event.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit, events
from app.core.context import Scope
from app.core.errors import AppError, InvalidState, NotFound
from app.db.enums import (
    CampaignStatus,
    JobKind,
    ProcessingStatus,
    RubricStatus,
    RunPurpose,
    RunStatus,
    WalletKind,
)
from app.db.models import Brief, Campaign, JudgeRun, Rubric, RubricCriterion, Submission, Team, Wallet
from app.schemas.campaigns import TransitionOption
from app.services.access import STATUS_LABEL, require_lecturer

CS = CampaignStatus

# Moves made by POST /campaigns/{id}/transition, in the order the interface offers them.
NEXT_STATES: dict[str, tuple[CampaignStatus, ...]] = {
    CS.DRAFT: (CS.OPEN, CS.ARCHIVED),
    CS.OPEN: (CS.FUNDING, CS.ARCHIVED),
    CS.FUNDING: (CS.LOCKED, CS.ARCHIVED),
    CS.LOCKED: (CS.REVIEW, CS.FUNDING, CS.ARCHIVED),
    CS.REVIEW: (CS.ARCHIVED,),
    CS.PUBLISHED: (CS.ARCHIVED,),
    CS.ARCHIVED: (),
}

# Each column records when the campaign LAST entered that state; the audit log keeps
# the complete history (for example several reopen/lock cycles).
TIMESTAMP_COLUMN: dict[str, str] = {
    CS.OPEN: "opened_at",
    CS.FUNDING: "funding_started_at",
    CS.LOCKED: "locked_at",
    CS.REVIEW: "review_started_at",
    CS.PUBLISHED: "published_at",
    CS.ARCHIVED: "archived_at",
}

_LABELS: dict[str, str] = {
    CS.OPEN: "Open the campaign",
    CS.FUNDING: "Start the investment window",
    CS.LOCKED: "Close and lock submissions",
    CS.REVIEW: "Start the review",
    CS.ARCHIVED: "Archive the campaign",
}
_REOPEN_LABEL = "Reopen investing"
_RUNNING_RUN_STATES = (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING_FOR_MODEL)


def label(status: str) -> str:
    return STATUS_LABEL.get(str(status), str(status))


def is_reopen(current: str, target: str) -> bool:
    return current == CS.LOCKED and target == CS.FUNDING


async def lock_campaign(s: Scope, campaign_id: uuid.UUID) -> Campaign:
    """Load a campaign with SELECT ... FOR UPDATE, so two lecturer tabs cannot change its
    status or settings at the same time. Row-level security turns another lecturer's
    campaign into "not found" (NFR1)."""
    result = await s.session.execute(
        select(Campaign)
        .where(Campaign.id == campaign_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    campaign = result.scalar_one_or_none()
    if campaign is None:
        raise NotFound("That campaign does not exist or you do not have access to it.")
    return campaign


# --------------------------------------------------------------------------- readiness
@dataclass(frozen=True)
class Readiness:
    """What the campaign has in place. Shared by the transition checks and the overview."""

    rubric_status: str | None  # None = no rubric uploaded yet
    criteria: int
    brief_status: str | None  # None = no brief uploaded yet
    latest_run_status: str | None  # newest official judging run, None = never judged
    latest_run_stale: bool
    judge_ready: bool  # a completed official run that is not stale exists

    @property
    def rubric_confirmed(self) -> bool:
        return self.rubric_status == RubricStatus.CONFIRMED and self.criteria > 0

    @property
    def brief_ready(self) -> bool:
        return self.brief_status == ProcessingStatus.READY


async def readiness(session: AsyncSession, campaign_id: uuid.UUID) -> Readiness:
    rubric = (
        await session.execute(
            select(Rubric.id, Rubric.status).where(Rubric.campaign_id == campaign_id, Rubric.is_current.is_(True))
        )
    ).first()
    criteria = 0
    if rubric is not None:
        criteria = (
            await session.execute(
                select(func.count()).select_from(RubricCriterion).where(RubricCriterion.rubric_id == rubric.id)
            )
        ).scalar_one()
    brief_status = (
        await session.execute(select(Brief.status).where(Brief.campaign_id == campaign_id, Brief.is_current.is_(True)))
    ).scalar_one_or_none()
    runs = (
        await session.execute(
            select(JudgeRun.status, JudgeRun.is_stale)
            .where(JudgeRun.campaign_id == campaign_id, JudgeRun.purpose == RunPurpose.OFFICIAL.value)
            .order_by(JudgeRun.created_at.desc())
        )
    ).all()
    latest = runs[0] if runs else None
    return Readiness(
        rubric_status=rubric.status if rubric else None,
        criteria=int(criteria),
        brief_status=brief_status,
        latest_run_status=latest.status if latest else None,
        latest_run_stale=bool(latest.is_stale) if latest else False,
        judge_ready=any(r.status == RunStatus.COMPLETED and not r.is_stale for r in runs),
    )


@dataclass(frozen=True)
class CampaignCounts:
    teams: int
    investors: int
    teams_without_proposal: int


async def campaign_counts(session: AsyncSession, campaign_id: uuid.UUID) -> CampaignCounts:
    """Small counts used for transition warnings."""
    teams = (
        await session.execute(
            select(func.count()).select_from(Team).where(Team.campaign_id == campaign_id, Team.removed_at.is_(None))
        )
    ).scalar_one()
    investors = (
        await session.execute(
            select(func.count())
            .select_from(Wallet)
            .where(
                Wallet.campaign_id == campaign_id,
                Wallet.kind == WalletKind.INVESTOR.value,
                Wallet.revoked_at.is_(None),
            )
        )
    ).scalar_one()
    with_proposal = (
        await session.execute(
            select(func.count(func.distinct(Submission.team_id)))
            .join(Team, Team.id == Submission.team_id)
            .where(
                Submission.campaign_id == campaign_id,
                Submission.is_current.is_(True),
                Submission.proposal_status == ProcessingStatus.READY.value,
                Team.removed_at.is_(None),
            )
        )
    ).scalar_one()
    return CampaignCounts(teams=int(teams), investors=int(investors), teams_without_proposal=int(teams - with_proposal))


# --------------------------------------------------------------------------- rules
def check_move(current: str, target: str) -> None:
    """Refuse moves that are never made through this endpoint, with the reason why."""
    if current == CS.ARCHIVED:
        raise InvalidState("This campaign is archived and read-only.", code="ARCHIVED")
    if target == CS.PUBLISHED:
        raise InvalidState(
            "Results are published from the Awards page, after you have checked and confirmed the awards.",
            code="USE_PUBLISH",
        )
    if current == CS.PUBLISHED and target == CS.REVIEW:
        raise InvalidState(
            "To change published results, use 'Revise results' on the Awards page. "
            "The published version is kept in the history.",
            code="USE_REVISE",
        )
    if target == current:
        raise InvalidState(f"The campaign is already {label(current)}.", code="NO_CHANGE")
    allowed = NEXT_STATES.get(current, ())
    if target not in allowed:
        options = ", ".join(label(a) for a in allowed) or "none"
        raise InvalidState(
            f"A campaign cannot move from {label(current)} to {label(target)}. From here it can move to: {options}.",
            code="INVALID_TRANSITION",
            details={"from": current, "to": target, "allowed": [str(a) for a in allowed]},
        )


def _weights_ok(campaign: Campaign) -> bool:
    total = Decimal(campaign.rubric_weight) + Decimal(campaign.funding_weight)
    return abs(total - 1) < Decimal("0.0001")


def _open_problems(campaign: Campaign, ready: Readiness) -> list[str]:
    """draft -> open: the Coach needs the rubric and the brief from the first minute (FR9, FR10)."""
    problems: list[str] = []
    if ready.rubric_status is None:
        problems.append("Upload the marking rubric and confirm its criteria.")
    elif ready.rubric_status != RubricStatus.CONFIRMED:
        problems.append("Check the parsed rubric criteria and confirm them.")
    elif ready.criteria == 0:
        problems.append("The confirmed rubric has no criteria. Upload the rubric again.")
    if ready.brief_status is None:
        problems.append("Upload the assignment brief so the Pitch Coach can explain it to students.")
    elif ready.brief_status == ProcessingStatus.PROCESSING:
        problems.append("The assignment brief is still being processed. Try again in a minute.")
    elif not ready.brief_ready:
        problems.append("The assignment brief could not be processed. Upload it again.")
    if not _weights_ok(campaign):
        problems.append("The rubric and funding weights must add up to 1.")
    return problems


def _funding_problems(campaign: Campaign, ready: Readiness) -> list[str]:
    """open -> funding: the rubric locks once investing starts, so a newer version uploaded
    while open must be confirmed first. Otherwise it could never be confirmed or replaced.
    A reopen (locked -> funding) is not checked: the rubric cannot change after Open."""
    if campaign.status != CS.OPEN:
        return []
    if ready.rubric_status is not None and ready.rubric_status != RubricStatus.CONFIRMED:
        return ["A new rubric version is waiting for your check. Confirm it before you start the investment window."]
    return []


def _review_problems(ready: Readiness) -> list[str]:
    """locked -> review: there must be judge scores to review, and they must belong to the
    final state of the campaign (a reopen makes earlier runs stale)."""
    if ready.judge_ready:
        return []
    if ready.latest_run_status is None:
        return ["Run the AI Judge before starting the review."]
    if ready.latest_run_stale:
        return ["The last judging run is out of date because investing was reopened. Run the AI Judge again."]
    if ready.latest_run_status in _RUNNING_RUN_STATES:
        return ["The AI Judge is still working. Start the review when the run has finished."]
    return ["The last judging run did not finish. Run the AI Judge again."]


def problems_for(campaign: Campaign, target: str, ready: Readiness) -> list[str]:
    if target == CS.OPEN:
        return _open_problems(campaign, ready)
    if target == CS.FUNDING:
        return _funding_problems(campaign, ready)
    if target == CS.REVIEW:
        return _review_problems(ready)
    return []


def warnings_for(campaign: Campaign, target: str, counts: CampaignCounts) -> list[str]:
    """Things worth knowing before a move that do not block it."""
    warnings: list[str] = []
    now = datetime.now(UTC)
    if target == CS.OPEN and counts.teams == 0:
        warnings.append("No teams have been formed yet. You can still form teams while the campaign is open.")
    if target in (CS.OPEN, CS.FUNDING) and campaign.closes_at is not None and campaign.closes_at < now:
        warnings.append("The planned closing date has passed. Update it in Settings so participants see the right deadline.")
    if target == CS.FUNDING:
        if is_reopen(campaign.status, target):
            warnings.append("Earlier judging runs will be marked out of date. Run the AI Judge again after the campaign locks.")
        elif counts.teams < 2:
            warnings.append("Investing works best with at least two teams.")
        if campaign.external_investors_enabled and counts.investors == 0:
            warnings.append("External investors are switched on, but nobody has been invited yet.")
    if target == CS.LOCKED and counts.teams_without_proposal:
        n = counts.teams_without_proposal
        warnings.append(
            f"{n} team{'s have' if n != 1 else ' has'} no processed proposal and cannot be scored by the AI Judge."
        )
    if target == CS.ARCHIVED and campaign.status != CS.PUBLISHED:
        warnings.append("Results have not been published. Archiving makes the campaign read-only for good.")
    return warnings


async def available_transitions(session: AsyncSession, campaign: Campaign) -> list[TransitionOption]:
    """Every move the lecturer can make now, with blocking problems and warnings, so the
    interface can explain a disabled button instead of failing after a click."""
    targets = NEXT_STATES.get(campaign.status, ())
    if not targets:
        return []
    ready = await readiness(session, campaign.id)
    counts = await campaign_counts(session, campaign.id)
    options: list[TransitionOption] = []
    for target in targets:
        reopen = is_reopen(campaign.status, target)
        problems = problems_for(campaign, target, ready)
        options.append(
            TransitionOption(
                to=target,
                label=_REOPEN_LABEL if reopen else _LABELS[target],
                kind="reopen" if reopen else ("archive" if target == CS.ARCHIVED else "advance"),
                allowed=not problems,
                requires_reason=reopen,
                problems=problems,
                warnings=warnings_for(campaign, target, counts),
            )
        )
    return options


# --------------------------------------------------------------------------- transition
@dataclass
class TransitionOutcome:
    campaign: Campaign
    from_status: str
    to_status: str
    warnings: list[str]
    stale_judge_runs: int
    cancelled_judge_runs: int = 0


_CANCEL_MESSAGES: dict[str, str] = {
    CS.FUNDING: "Cancelled because investing was reopened. Run the AI Judge again once the campaign locks.",
    CS.ARCHIVED: "Cancelled because the campaign was archived.",
}


async def _cancel_active_runs(session: AsyncSession, campaign_id: uuid.UUID, target: str) -> list[uuid.UUID]:
    """B5: reopening or archiving makes every queued, running or waiting judging run
    pointless (a reopen changes funding and submissions; an archive is final). Marking them
    stale was not enough: they kept calling the model. Cancel the runs and their queued jobs
    in this transaction; a task already talking to the model sees the cancelled run when it
    stores its result and stops (the same contract as the lecturer's Cancel button)."""
    cancelled = (
        await session.execute(
            update(JudgeRun)
            .where(JudgeRun.campaign_id == campaign_id, JudgeRun.status.in_([str(s) for s in _RUNNING_RUN_STATES]))
            .values(status=RunStatus.CANCELLED.value, finished_at=func.now(), status_message=_CANCEL_MESSAGES[target])
            .returning(JudgeRun.id)
            .execution_options(synchronize_session=False)
        )
    ).scalars().all()
    if cancelled:
        await session.execute(
            text(
                "UPDATE jobs SET status = 'cancelled', finished_at = now(), updated_at = now() "
                "WHERE kind = :kind AND status IN ('queued', 'waiting') AND payload ->> 'run_id' = ANY(:runs)"
            ),
            {"kind": JobKind.JUDGE_RUN.value, "runs": [str(run_id) for run_id in cancelled]},
        )
    return list(cancelled)


async def _mark_runs_stale(session: AsyncSession, campaign_id: uuid.UUID) -> int:
    """After a reopen, funding (and possibly submissions) can change, so every earlier
    judging run no longer describes the final campaign and must not be reviewed."""
    result = await session.execute(
        update(JudgeRun)
        .where(JudgeRun.campaign_id == campaign_id, JudgeRun.is_stale.is_(False))
        .values(is_stale=True)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


async def transition(s: Scope, campaign_id: uuid.UUID, target: CampaignStatus, reason: str | None) -> TransitionOutcome:
    """Move the campaign to `target` after checking the rules above."""
    campaign = await lock_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    current = str(campaign.status)
    check_move(current, target)
    reason = (reason or "").strip() or None
    if is_reopen(current, target) and not reason:
        raise AppError(
            "Explain why you are reopening investing. The reason is kept in the audit log.",
            code="REASON_REQUIRED",
            field="reason",
            status_code=422,
        )
    problems = problems_for(campaign, target, await readiness(s.session, campaign.id))
    if problems:
        raise InvalidState(
            f"The campaign is not ready to move to {label(target)}. " + " ".join(problems),
            code="PRECONDITIONS_NOT_MET",
            details={"to": str(target), "problems": problems},
        )
    warnings = warnings_for(campaign, target, await campaign_counts(s.session, campaign.id))

    campaign.status = target.value
    setattr(campaign, TIMESTAMP_COLUMN[target], datetime.now(UTC))
    cancelled: list[uuid.UUID] = []
    if target in _CANCEL_MESSAGES:  # reopen (locked -> funding) or archive
        cancelled = await _cancel_active_runs(s.session, campaign.id, target)
    stale = await _mark_runs_stale(s.session, campaign.id) if is_reopen(current, target) else 0
    await s.session.flush()  # the lifecycle trigger re-checks the move here

    await audit.record(
        s.session,
        s.ctx,
        "campaign.transition",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="campaign",
        entity_id=campaign.id,
        payload={
            "from": current,
            "to": target.value,
            "reason": reason,
            "stale_judge_runs": stale,
            "cancelled_judge_runs": [str(run_id) for run_id in cancelled],
        },
        ip=s.ip,
    )
    await events.publish(
        s.session,
        campaign.id,
        "lifecycle",
        {"from": current, "to": target.value, "status_label": label(target)},
    )
    for run_id in cancelled:  # the lecturer's judging page shows the runs as cancelled at once
        await events.publish(
            s.session, campaign.id, "judge_progress",
            {"run_id": str(run_id), "status": RunStatus.CANCELLED.value, "message": _CANCEL_MESSAGES[target]},
        )
    await s.session.refresh(campaign)
    return TransitionOutcome(campaign, current, target.value, warnings, stale, len(cancelled))
