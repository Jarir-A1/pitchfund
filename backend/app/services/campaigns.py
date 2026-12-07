"""Campaigns: creation and settings (FR2, FR3, FR32, FR33), role-aware views, cloning for a
new cohort (FR34) and the lecturer's overview.

Settings rules (SPEC 4.2)
  * Every change is audited as `campaign.settings_changed` with {field: [old, new]}; once the
    campaign has left draft a reason is required (FR32), and `settings_version` goes up so
    participants are asked to re-acknowledge the rules and data notice (FR33).
  * Money rules are locked from the funding window onwards: changing a cap or a balance
    while people invest would treat wallets unequally (FR3, NFR2).
  * Scoring rules can change until results are published (then "Revise results" first).
  * Archived campaigns are read-only (also enforced by a database trigger).

Lifecycle moves live in services/lifecycle.py, teams in services/teams.py.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import exists, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core import audit, events
from app.core.context import Scope
from app.core.errors import AppError, InvalidState
from app.core.storage import get_storage, make_key
from app.db.enums import (
    CampaignStatus,
    EntryType,
    ProcessingStatus,
    RubricStatus,
    ScoringMode,
    SourceType,
    WalletKind,
)
from app.db.models import (
    Brief,
    Campaign,
    LedgerEntry,
    NoticeAcknowledgement,
    Rubric,
    RubricCriterion,
    Submission,
    Team,
    TeamMember,
    User,
    Wallet,
)
from app.schemas.campaigns import (
    CampaignCreate,
    CampaignDetail,
    CampaignList,
    CampaignListItem,
    CampaignListViewer,
    CampaignManage,
    CampaignOverview,
    CampaignStats,
    CampaignTimeline,
    CampaignUpdate,
    CampaignViewer,
    ChecklistItem,
    CloneCopied,
    FieldLock,
    KindCompletion,
    NextStep,
    OverviewStats,
    StepAction,
    TeamFunding,
    WalletCompletion,
)
from app.services import lifecycle
from app.services.access import (
    STATUS_LABEL,
    load_campaign,
    my_team,
    my_wallet,
    require_lecturer,
    require_not_archived,
)
from app.services.funding import campaign_totals

log = logging.getLogger("pitchfund.campaigns")
CS = CampaignStatus

# --------------------------------------------------------------------------- constants
# Every column a lecturer may set, in the order the settings form shows them.
SETTINGS_FIELDS: tuple[str, ...] = (
    "title",
    "module_code",
    "description",
    "opens_at",
    "closes_at",
    "student_opening_balance",
    "investor_opening_balance",
    "investment_cap",
    "min_distinct_allocations",
    "exclude_incomplete_wallets",
    "scoring_mode",
    "rubric_weight",
    "funding_weight",
    "funding_visibility",
    "funding_threshold",
    "backer_visibility",
    "anonymised_display",
    "external_investors_enabled",
    "show_ranking_to_participants",
    "coach_hourly_limit",
    "retention_days",
    "data_notice",
)
MONEY_FIELDS: tuple[str, ...] = (
    "student_opening_balance",
    "investor_opening_balance",
    "investment_cap",
    "min_distinct_allocations",
    "exclude_incomplete_wallets",
)
SCORING_FIELDS: tuple[str, ...] = ("scoring_mode", "rubric_weight", "funding_weight")
NULLABLE_FIELDS = frozenset({"module_code", "opens_at", "closes_at"})

MONEY_LOCKED_STATES = (CS.FUNDING, CS.LOCKED, CS.REVIEW, CS.PUBLISHED)
SCORING_LOCKED_STATES = (CS.PUBLISHED,)
RUNNING_STATES = (CS.DRAFT, CS.OPEN, CS.FUNDING)  # states with a deadline ahead

MONEY_LOCK_REASON = (
    "Money rules are fixed once the investment window has opened, so every wallet plays by the same rules."
)
SCORING_LOCK_REASON = "Results are published. Revise the results before changing how they are scored."

# Shown when a lecturer raises the funding weight above 10% (SPEC 4.2). The evidence behind
# the 10% guideline (IR 3.4.6 survey) belongs in the report, not on the page.
FUNDING_WEIGHT_NOTE = (
    "A funding weight above 10% lets popularity count for more than the quality of the work. Consider "
    "10% or less, or use Separate prize mode to keep funding out of the grade."
)

# FR33 default notice (SPEC 4.2). services.auth uses the same template for campaigns without a
# notice, so participants always see identical wording. Retention is enforced by the worker
# (services.deletion.purge_expired_campaigns). The legal basis is discussed in the report.
DATA_NOTICE_TEMPLATE = (
    "What is collected: your name, university email address, team membership, uploaded proposal, "
    "slides and video link, Pitch Coach requests, investments and, after the campaign, rubric scores. "
    "Purpose: to run the {title} pitch assignment. Use of AI: your text is sent only to the AI model "
    "providers configured by the university, only to produce hints and scores, and it is never used to "
    "train or fine-tune any model. Retention: the data is kept for {retention_days} days after the "
    "campaign is archived and is then deleted automatically. Your rights: you may ask {lecturer} to "
    "see or correct your data."
)

FIELD_LABELS: dict[str, str] = {
    "title": "The title",
    "description": "The description",
    "student_opening_balance": "The student opening balance",
    "investor_opening_balance": "The investor opening balance",
    "investment_cap": "The investment cap",
    "min_distinct_allocations": "The minimum number of teams to back",
    "exclude_incomplete_wallets": "The incomplete-wallet rule",
    "scoring_mode": "The scoring mode",
    "rubric_weight": "The rubric weight",
    "funding_weight": "The funding weight",
    "funding_visibility": "Funding visibility",
    "funding_threshold": "The investment threshold",
    "backer_visibility": "Backer visibility",
    "anonymised_display": "Anonymised display",
    "external_investors_enabled": "External investors",
    "show_ranking_to_participants": "Ranking visibility",
    "coach_hourly_limit": "The Coach limit",
    "retention_days": "The retention period",
}

_STATUS_TEXT: dict[str, dict[str, str]] = {
    "draft": {
        "lecturer": "You are setting up this campaign. Students cannot upload or invest yet.",
        "student": "Your lecturer is still setting up this campaign.",
        "investor": "The campaign has not opened yet.",
    },
    "open": {
        "lecturer": "Teams are uploading their work and can use the Pitch Coach. Investing has not started.",
        "student": "Upload your proposal, slides and pitch video, and use the Pitch Coach. Investing opens later.",
        "investor": "Teams are preparing their pitches. Investing opens soon.",
    },
    "funding": {
        "lecturer": "The investment window is open. Teams can still update their submissions.",
        "student": "Back other teams with your virtual dollars. You can still update your own submission.",
        "investor": "Browse the pitches and back the teams you believe in.",
    },
    "locked": {
        "lecturer": "Submissions and investing are closed. The AI Judge can now score the proposals.",
        "student": "Submissions and investing are closed. Results are published after marking.",
        "investor": "Investing is closed. The awards are announced after marking.",
    },
    "review": {
        "lecturer": "Check the evidence behind every AI score, adjust where needed, then publish the awards.",
        "student": "Your lecturer is reviewing the marks.",
        "investor": "Your lecturer is reviewing the results.",
    },
    "published": {
        "lecturer": "Results are published.",
        "student": "Results are published. Open your team's scorecard.",
        "investor": "The awards have been announced.",
    },
    "archived": {
        "lecturer": "This campaign is archived and read-only. You can start a new cohort from it.",
        "student": "This campaign has finished and is archived.",
        "investor": "This campaign has finished and is archived.",
    },
}


# --------------------------------------------------------------------------- small helpers
def render_data_notice(title: str, lecturer: str, retention_days: int) -> str:
    return DATA_NOTICE_TEMPLATE.format(title=title, lecturer=lecturer, retention_days=retention_days)


def days_left(campaign: Campaign, now: datetime | None = None) -> int | None:
    """Whole days until the planned close, while the campaign is still running."""
    if campaign.closes_at is None or campaign.status not in RUNNING_STATES:
        return None
    seconds = (campaign.closes_at - (now or datetime.now(UTC))).total_seconds()
    return max(0, math.ceil(seconds / 86400))


def describe_status(status: str, role: str) -> str:
    texts = _STATUS_TEXT.get(str(status), {})
    return texts.get(role, texts.get("student", ""))


def plain(value: Any) -> Any:
    """JSON-friendly copy of a setting value for audit payloads and API responses."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, StrEnum):
        return value.value
    return value


def _stored(value: Any) -> Any:
    """Value as it is written to the database (enums as their plain string)."""
    return value.value if isinstance(value, StrEnum) else value


async def user_names(session: AsyncSession, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    ids = list(set(user_ids))
    if not ids:
        return {}
    rows = (await session.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all()
    return {r.id: r.full_name for r in rows}


async def lecturer_name(session: AsyncSession, user_id: uuid.UUID) -> str:
    return (await user_names(session, [user_id])).get(user_id, "your lecturer")


def _bad_input(message: str, field: str) -> AppError:
    return AppError(message, code="VALIDATION_ERROR", field=field, status_code=422)


def validate_cross_fields(values: Mapping[str, Any]) -> None:
    """Rules that involve two fields. Used for creation and for the merged result of a PATCH."""
    opens, closes = values.get("opens_at"), values.get("closes_at")
    if opens is not None and closes is not None and closes <= opens:
        raise _bad_input("The closing time must be after the opening time.", "closes_at")
    total = Decimal(values["rubric_weight"]) + Decimal(values["funding_weight"])
    if abs(total - 1) >= Decimal("0.0001"):
        raise _bad_input(
            f"The rubric weight and the funding weight must add up to 1 (they add up to {total.normalize()}).",
            "funding_weight",
        )


def _funding_weight_note(campaign: Campaign) -> str | None:
    graded = campaign.scoring_mode == ScoringMode.GRADED
    return FUNDING_WEIGHT_NOTE if graded and Decimal(campaign.funding_weight) > Decimal("0.100") else None


# --------------------------------------------------------------------------- create
async def create_campaign(s: Scope, body: CampaignCreate) -> Campaign:
    """New draft campaign owned by the signed-in lecturer (FR2, FR3)."""
    values = {name: _stored(getattr(body, name)) for name in SETTINGS_FIELDS}
    validate_cross_fields(values)
    if not (values["data_notice"] or "").strip():
        owner = await lecturer_name(s.session, s.user.id)
        values["data_notice"] = render_data_notice(values["title"], owner, values["retention_days"])
    campaign = Campaign(owner_lecturer_id=s.user.id, status=CS.DRAFT.value, settings_version=1, **values)
    s.session.add(campaign)
    await s.session.flush()
    await audit.record(
        s.session,
        s.ctx,
        "campaign.created",
        owner_lecturer_id=s.user.id,
        campaign_id=campaign.id,
        entity_type="campaign",
        entity_id=campaign.id,
        payload={"title": campaign.title, "settings": {k: plain(v) for k, v in values.items() if k != "data_notice"}},
        ip=s.ip,
    )
    await s.session.refresh(campaign)
    return campaign


# --------------------------------------------------------------------------- update
def locked_fields(campaign: Campaign) -> dict[str, str]:
    """Fields that cannot change in the campaign's current state -> why."""
    if campaign.status == CS.ARCHIVED:
        return {name: "This campaign is archived and read-only." for name in SETTINGS_FIELDS}
    locks: dict[str, str] = {}
    if campaign.status in MONEY_LOCKED_STATES:
        locks.update(dict.fromkeys(MONEY_FIELDS, MONEY_LOCK_REASON))
    if campaign.status in SCORING_LOCKED_STATES:
        locks.update(dict.fromkeys(SCORING_FIELDS, SCORING_LOCK_REASON))
    return locks


def field_locks(campaign: Campaign) -> list[FieldLock]:
    grouped: dict[str, list[str]] = {}
    for name, reason in locked_fields(campaign).items():
        grouped.setdefault(reason, []).append(name)
    return [FieldLock(fields=names, reason=reason) for reason, names in grouped.items()]


@dataclass
class SettingsChange:
    campaign: Campaign
    changes: dict[str, list[Any]]
    wallets_updated: int
    warnings: list[str]


def _reject_nulls(sent: Mapping[str, Any]) -> None:
    for name, value in sent.items():
        if value is None and name not in NULLABLE_FIELDS and name != "data_notice":
            raise _bad_input(f"{FIELD_LABELS.get(name, name)} cannot be empty.", name)


def _resolve_notice(campaign: Campaign, new_values: dict[str, Any], owner: str) -> None:
    """FR33: an empty notice means "use the standard one"; the standard notice follows title
    and retention changes, but a notice the lecturer wrote is never overwritten."""
    title = new_values.get("title", campaign.title)
    retention = new_values.get("retention_days", campaign.retention_days)
    fresh = render_data_notice(title, owner, retention)
    if "data_notice" in new_values:
        if not (new_values["data_notice"] or "").strip():
            new_values["data_notice"] = fresh
        return
    was_standard = campaign.data_notice.strip() == render_data_notice(campaign.title, owner, campaign.retention_days)
    if was_standard and fresh != campaign.data_notice:
        new_values["data_notice"] = fresh


def _check_locks(campaign: Campaign, changed: Iterable[str]) -> None:
    locks = locked_fields(campaign)
    for name in changed:
        if name in locks:
            raise InvalidState(locks[name], code="SETTINGS_LOCKED", field=name, details={"status": campaign.status})


async def _sync_opening_balances(s: Scope, campaign: Campaign, changes: Mapping[str, tuple[Any, Any]]) -> int:
    """Draft/open only (money is locked later), so nobody has invested yet: existing wallets
    simply take the new opening balance. The NOT EXISTS guard keeps that true by construction.
    Investor wallets the lecturer gave a custom amount keep their amount."""
    untouched = ~exists().where(LedgerEntry.wallet_id == Wallet.id)
    updated = 0
    if "student_opening_balance" in changes:
        _, new = changes["student_opening_balance"]
        result = await s.session.execute(
            update(Wallet)
            .where(Wallet.campaign_id == campaign.id, Wallet.kind == WalletKind.STUDENT.value, untouched)
            .values(opening_balance=new)
            .execution_options(synchronize_session=False)
        )
        updated += int(result.rowcount or 0)
    if "investor_opening_balance" in changes:
        old, new = changes["investor_opening_balance"]
        result = await s.session.execute(
            update(Wallet)
            .where(
                Wallet.campaign_id == campaign.id,
                Wallet.kind == WalletKind.INVESTOR.value,
                Wallet.opening_balance == old,
                untouched,
            )
            .values(opening_balance=new)
            .execution_options(synchronize_session=False)
        )
        updated += int(result.rowcount or 0)
    return updated


def _update_warnings(campaign: Campaign, changed: Iterable[str]) -> list[str]:
    changed = set(changed)
    warnings: list[str] = []
    if changed & {"funding_weight", "rubric_weight", "scoring_mode"} and _funding_weight_note(campaign):
        warnings.append(FUNDING_WEIGHT_NOTE)
    if "external_investors_enabled" in changed and not campaign.external_investors_enabled:
        warnings.append("Invited investors keep their wallets but cannot open the campaign while this is switched off.")
    if campaign.status != CS.DRAFT:
        warnings.append("Participants will be asked to read the updated rules and data notice again.")
    return warnings


async def update_campaign(s: Scope, campaign_id: uuid.UUID, body: CampaignUpdate) -> SettingsChange:
    """PATCH /campaigns/{id}: apply, validate, audit and announce a settings change (FR32)."""
    campaign = await lifecycle.lock_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_not_archived(campaign)
    sent = body.model_dump(exclude_unset=True)
    reason = (sent.pop("reason", None) or "").strip() or None
    _reject_nulls(sent)
    new_values = {name: _stored(value) for name, value in sent.items()}
    _resolve_notice(campaign, new_values, await lecturer_name(s.session, campaign.owner_lecturer_id))
    changes = {
        name: (getattr(campaign, name), value)
        for name, value in new_values.items()
        if getattr(campaign, name) != value
    }
    if not changes:
        return SettingsChange(campaign, {}, 0, [])
    _check_locks(campaign, changes)
    merged = {name: getattr(campaign, name) for name in SETTINGS_FIELDS} | {n: new for n, (_, new) in changes.items()}
    validate_cross_fields(merged)
    if campaign.status != CS.DRAFT and not reason:
        raise AppError(
            "Explain why you are changing these settings. The reason is kept in the audit log.",
            code="REASON_REQUIRED",
            field="reason",
            status_code=422,
        )

    for name, (_, new) in changes.items():
        setattr(campaign, name, new)
    wallets_updated = await _sync_opening_balances(s, campaign, changes)
    campaign.settings_version += 1
    await s.session.flush()

    audit_changes = {name: [plain(old), plain(new)] for name, (old, new) in changes.items()}
    await audit.record(
        s.session,
        s.ctx,
        "campaign.settings_changed",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="campaign",
        entity_id=campaign.id,
        payload={
            "changes": audit_changes,
            "reason": reason,
            "settings_version": campaign.settings_version,
            "wallets_updated": wallets_updated,
        },
        ip=s.ip,
    )
    await events.publish(
        s.session, campaign.id, "settings", {"settings_version": campaign.settings_version, "fields": sorted(changes)}
    )
    await s.session.refresh(campaign)
    return SettingsChange(campaign, audit_changes, wallets_updated, _update_warnings(campaign, changes))


# --------------------------------------------------------------------------- detail view
async def _acknowledged(session: AsyncSession, campaign: Campaign, user_id: uuid.UUID) -> bool:
    row = await session.execute(
        select(NoticeAcknowledgement.id)
        .where(
            NoticeAcknowledgement.campaign_id == campaign.id,
            NoticeAcknowledgement.user_id == user_id,
            NoticeAcknowledgement.settings_version == campaign.settings_version,
        )
        .limit(1)
    )
    return row.first() is not None


async def _viewer(s: Scope, campaign: Campaign, is_owner: bool) -> CampaignViewer:
    if is_owner:
        return CampaignViewer(
            role="lecturer", is_owner=True, notice_version=campaign.settings_version, notice_acknowledged=True
        )
    team = await my_team(s, campaign.id)
    wallet = await my_wallet(s, campaign.id)
    return CampaignViewer(
        role=s.user.role,
        is_owner=False,
        team_id=team.id if team else None,
        team_name=team.name if team else None,
        team_code=team.code if team else None,
        wallet_id=wallet.id if wallet else None,
        notice_version=campaign.settings_version,
        notice_acknowledged=await _acknowledged(s.session, campaign, s.user.id),
    )


async def _manage(s: Scope, campaign: Campaign) -> CampaignManage:
    return CampaignManage(
        funding_threshold=campaign.funding_threshold,
        show_ranking_to_participants=campaign.show_ranking_to_participants,
        coach_hourly_limit=campaign.coach_hourly_limit,
        cloned_from_id=campaign.cloned_from_id,
        updated_at=campaign.updated_at,
        reason_required=campaign.status != CS.DRAFT,
        locked_fields=sorted(locked_fields(campaign)),
        locks=field_locks(campaign),
        transitions=await lifecycle.available_transitions(s.session, campaign),
        funding_weight_note=_funding_weight_note(campaign),
    )


def _timeline(campaign: Campaign) -> CampaignTimeline:
    return CampaignTimeline(
        created_at=campaign.created_at,
        opened_at=campaign.opened_at,
        funding_started_at=campaign.funding_started_at,
        locked_at=campaign.locked_at,
        review_started_at=campaign.review_started_at,
        published_at=campaign.published_at,
        archived_at=campaign.archived_at,
    )


async def build_detail(s: Scope, campaign: Campaign) -> CampaignDetail:
    """Role-aware projection: participants get the rules they play by and the data notice;
    only the owning lecturer gets the `manage` block (locks, transitions, internal settings)."""
    is_owner = s.user.role == "lecturer" and campaign.owner_lecturer_id == s.user.id
    return CampaignDetail(
        id=campaign.id,
        title=campaign.title,
        module_code=campaign.module_code,
        description=campaign.description,
        status=campaign.status,
        status_label=STATUS_LABEL.get(campaign.status, campaign.status),
        status_description=describe_status(campaign.status, s.user.role),
        opens_at=campaign.opens_at,
        closes_at=campaign.closes_at,
        days_left=days_left(campaign),
        lecturer_name=await lecturer_name(s.session, campaign.owner_lecturer_id),
        student_opening_balance=campaign.student_opening_balance,
        investor_opening_balance=campaign.investor_opening_balance,
        investment_cap=campaign.investment_cap,
        min_distinct_allocations=campaign.min_distinct_allocations,
        exclude_incomplete_wallets=campaign.exclude_incomplete_wallets,
        scoring_mode=campaign.scoring_mode,
        rubric_weight=float(campaign.rubric_weight),
        funding_weight=float(campaign.funding_weight),
        funding_visibility=campaign.funding_visibility,
        backer_visibility=campaign.backer_visibility,
        anonymised_display=campaign.anonymised_display,
        external_investors_enabled=campaign.external_investors_enabled,
        data_notice=campaign.data_notice,
        retention_days=campaign.retention_days,
        settings_version=campaign.settings_version,
        timeline=_timeline(campaign),
        viewer=await _viewer(s, campaign, is_owner),
        manage=await _manage(s, campaign) if is_owner else None,
    )


# --------------------------------------------------------------------------- list view
async def _count_map(session: AsyncSession, stmt: Any) -> dict[uuid.UUID, int]:
    return {row[0]: int(row[1]) for row in (await session.execute(stmt)).all()}


async def _lecturer_list(s: Scope) -> list[CampaignListItem]:
    campaigns = (
        (
            await s.session.execute(
                select(Campaign).where(Campaign.owner_lecturer_id == s.user.id).order_by(Campaign.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    ids = [c.id for c in campaigns]
    if not ids:
        return []
    active_team = Team.removed_at.is_(None)
    teams = await _count_map(
        s.session,
        select(Team.campaign_id, func.count()).where(Team.campaign_id.in_(ids), active_team).group_by(Team.campaign_id),
    )
    students = await _count_map(
        s.session,
        select(TeamMember.campaign_id, func.count())
        .join(Team, Team.id == TeamMember.team_id)
        .where(TeamMember.campaign_id.in_(ids), TeamMember.removed_at.is_(None), active_team)
        .group_by(TeamMember.campaign_id),
    )
    investors = await _count_map(
        s.session,
        select(Wallet.campaign_id, func.count())
        .where(Wallet.campaign_id.in_(ids), Wallet.kind == WalletKind.INVESTOR.value, Wallet.revoked_at.is_(None))
        .group_by(Wallet.campaign_id),
    )
    submission_rows = (
        await s.session.execute(
            select(
                Submission.campaign_id,
                func.count(),
                func.count().filter(Submission.proposal_status == ProcessingStatus.READY.value),
            )
            .join(Team, Team.id == Submission.team_id)
            .where(Submission.campaign_id.in_(ids), Submission.is_current.is_(True), active_team)
            .group_by(Submission.campaign_id)
        )
    ).all()
    submissions = {r[0]: (int(r[1]), int(r[2])) for r in submission_rows}
    items: list[CampaignListItem] = []
    for campaign in sorted(campaigns, key=lambda c: c.status == CS.ARCHIVED):  # archived last, stable
        totals = await campaign_totals(s.session, campaign.id)
        sub_count, ready_count = submissions.get(campaign.id, (0, 0))
        items.append(
            _list_item(
                campaign,
                s.user.full_name,
                stats=CampaignStats(
                    teams=teams.get(campaign.id, 0),
                    students=students.get(campaign.id, 0),
                    investors=investors.get(campaign.id, 0),
                    raised=totals.campaign_total or 0,
                    proposals_ready=ready_count,
                    submissions=sub_count,
                ),
            )
        )
    return items


async def _participant_list(s: Scope) -> list[CampaignListItem]:
    """Campaigns a student or investor takes part in (their memberships decide, layer 2 RLS)."""
    ids = list(s.ctx.campaign_ids)
    if not ids:
        return []
    campaigns = (
        (await s.session.execute(select(Campaign).where(Campaign.id.in_(ids)).order_by(Campaign.created_at.desc())))
        .scalars()
        .all()
    )
    if s.user.role == "investor":  # investors only take part while the lecturer allows it (FR20)
        campaigns = [c for c in campaigns if c.external_investors_enabled]
    team_rows = (
        await s.session.execute(
            select(TeamMember.campaign_id, Team.id, Team.name, Team.code)
            .join(Team, Team.id == TeamMember.team_id)
            .where(TeamMember.user_id == s.user.id, TeamMember.removed_at.is_(None), Team.removed_at.is_(None))
        )
    ).all()
    teams = {r[0]: r for r in team_rows}
    wallet_rows = (
        await s.session.execute(
            text("SELECT wallet_id, campaign_id, balance, invested FROM wallet_balances WHERE user_id = :u"),
            {"u": s.user.id},
        )
    ).all()
    wallets = {r.campaign_id: r for r in wallet_rows}
    ack_rows = (
        await s.session.execute(
            select(NoticeAcknowledgement.campaign_id, NoticeAcknowledgement.settings_version).where(
                NoticeAcknowledgement.user_id == s.user.id
            )
        )
    ).all()
    acks = {(r[0], r[1]) for r in ack_rows}
    owners = await user_names(s.session, [c.owner_lecturer_id for c in campaigns])
    items: list[CampaignListItem] = []
    for campaign in sorted(campaigns, key=lambda c: c.status == CS.ARCHIVED):
        team, wallet = teams.get(campaign.id), wallets.get(campaign.id)
        viewer = CampaignListViewer(
            role=s.user.role,
            team_id=team[1] if team else None,
            team_name=team[2] if team else None,
            team_code=team[3] if team else None,
            wallet_id=wallet.wallet_id if wallet else None,
            balance=int(wallet.balance) if wallet else None,
            invested=int(wallet.invested) if wallet else None,
            notice_acknowledged=(campaign.id, campaign.settings_version) in acks,
        )
        items.append(_list_item(campaign, owners.get(campaign.owner_lecturer_id, "your lecturer"), viewer=viewer))
    return items


def _list_item(
    campaign: Campaign,
    lecturer: str,
    *,
    stats: CampaignStats | None = None,
    viewer: CampaignListViewer | None = None,
) -> CampaignListItem:
    return CampaignListItem(
        id=campaign.id,
        title=campaign.title,
        module_code=campaign.module_code,
        description=campaign.description,
        status=campaign.status,
        status_label=STATUS_LABEL.get(campaign.status, campaign.status),
        opens_at=campaign.opens_at,
        closes_at=campaign.closes_at,
        days_left=days_left(campaign),
        lecturer_name=lecturer,
        created_at=campaign.created_at,
        stats=stats,
        viewer=viewer,
    )


async def list_campaigns(s: Scope) -> CampaignList:
    items = await (_lecturer_list(s) if s.user.role == "lecturer" else _participant_list(s))
    return CampaignList(campaigns=items)


# --------------------------------------------------------------------------- clone (FR34)
async def _copy_file(key: str | None, campaign_id: uuid.UUID, kind: str, filename: str | None) -> str | None:
    """Copy an uploaded file so the new cohort never depends on the archived campaign's files
    (retention clean-up of the old campaign must not break the new one)."""
    if not key:
        return None
    storage = get_storage()
    try:
        data = await storage.get(key)
    except AppError:
        log.warning("clone: source file %s is missing; the copy keeps the text only", key)
        return None
    new_key = make_key("campaigns", campaign_id, kind, "v1", filename=filename or key)
    await storage.put(new_key, data)
    return new_key


_COPY_CHUNKS_SQL = text(
    """
    INSERT INTO document_chunks (owner_lecturer_id, campaign_id, source_type, source_id, criterion_id,
                                 chunk_index, heading, content_text, char_start, char_end, token_count,
                                 embedding, embedding_model)
    SELECT d.owner_lecturer_id, :campaign, d.source_type, :new_source, nc.id,
           d.chunk_index, d.heading, d.content_text, d.char_start, d.char_end, d.token_count,
           d.embedding, d.embedding_model
      FROM document_chunks d
      LEFT JOIN rubric_criteria oc ON oc.id = d.criterion_id
      LEFT JOIN rubric_criteria nc ON nc.rubric_id = :new_source AND nc.code = oc.code
     WHERE d.source_type = :source_type AND d.source_id = :old_source
    """
)


async def _copy_chunks(
    session: AsyncSession, source_type: SourceType, old_source: uuid.UUID, new_source: uuid.UUID, campaign_id: uuid.UUID
) -> int:
    """Copy retrieval chunks inside PostgreSQL (embeddings included, no re-embedding). Rubric
    chunks are re-pointed at the new criteria by code, which is unique within a rubric, so
    the offsets keep pointing into an identical canonical text."""
    result = await session.execute(
        _COPY_CHUNKS_SQL,
        {"campaign": campaign_id, "new_source": new_source, "old_source": old_source, "source_type": source_type.value},
    )
    return int(result.rowcount or 0)


async def _clone_rubric(s: Scope, source: Campaign, clone: Campaign, copied: CloneCopied) -> None:
    rubric = (
        await s.session.execute(
            select(Rubric).where(
                Rubric.campaign_id == source.id,
                Rubric.is_current.is_(True),
                Rubric.status == RubricStatus.CONFIRMED.value,
            )
        )
    ).scalar_one_or_none()
    if rubric is None:
        return
    storage_key = await _copy_file(rubric.storage_key, clone.id, "rubric", rubric.source_filename)
    new_rubric = Rubric(
        campaign_id=clone.id,
        owner_lecturer_id=clone.owner_lecturer_id,
        version_no=1,
        is_current=True,
        source_filename=rubric.source_filename,
        storage_key=storage_key,
        mime_type=rubric.mime_type,
        source_text=rubric.source_text,
        canonical_text=rubric.canonical_text,
        status=RubricStatus.CONFIRMED.value,
        parse_method=rubric.parse_method,
        quality_report={**rubric.quality_report, "cloned_from": {"campaign_id": str(source.id), "rubric_id": str(rubric.id)}},
        uploaded_by=s.user.id,
        confirmed_by=s.user.id,
        confirmed_at=datetime.now(UTC),
    )
    s.session.add(new_rubric)
    await s.session.flush()
    criteria = (
        (
            await s.session.execute(
                select(RubricCriterion).where(RubricCriterion.rubric_id == rubric.id).order_by(RubricCriterion.position)
            )
        )
        .scalars()
        .all()
    )
    for criterion in criteria:
        s.session.add(
            RubricCriterion(
                rubric_id=new_rubric.id,
                campaign_id=clone.id,
                owner_lecturer_id=clone.owner_lecturer_id,
                code=criterion.code,
                title=criterion.title,
                descriptor_text=criterion.descriptor_text,
                char_start=criterion.char_start,
                char_end=criterion.char_end,
                max_score=criterion.max_score,
                weight=criterion.weight,
                position=criterion.position,
                levels=list(criterion.levels),
            )
        )
    await s.session.flush()
    copied.rubric = True
    copied.criteria = len(criteria)
    copied.files += 1 if storage_key else 0
    copied.rubric_chunks = await _copy_chunks(s.session, SourceType.RUBRIC, rubric.id, new_rubric.id, clone.id)


async def _clone_brief(s: Scope, source: Campaign, clone: Campaign, copied: CloneCopied) -> None:
    brief = (
        await s.session.execute(select(Brief).where(Brief.campaign_id == source.id, Brief.is_current.is_(True)))
    ).scalar_one_or_none()
    if brief is None:
        return
    storage_key = await _copy_file(brief.storage_key, clone.id, "brief", brief.source_filename)
    new_brief = Brief(
        campaign_id=clone.id,
        owner_lecturer_id=clone.owner_lecturer_id,
        version_no=1,
        is_current=True,
        source_filename=brief.source_filename,
        storage_key=storage_key,
        mime_type=brief.mime_type,
        source_text=brief.source_text,
        status=brief.status,
        uploaded_by=s.user.id,
    )
    s.session.add(new_brief)
    await s.session.flush()
    copied.brief = True
    copied.files += 1 if storage_key else 0
    copied.brief_chunks = await _copy_chunks(s.session, SourceType.BRIEF, brief.id, new_brief.id, clone.id)


async def clone_campaign(s: Scope, campaign_id: uuid.UUID, title: str) -> tuple[Campaign, CloneCopied]:
    """Start a new cohort (FR34): a fresh draft with the same settings, the confirmed rubric
    (still confirmed, same criteria and spans) and the current brief. Teams, wallets,
    submissions and scores are never copied, and the source campaign is not changed."""
    source = await load_campaign(s, campaign_id)
    require_lecturer(s, source)
    owner = await lecturer_name(s.session, source.owner_lecturer_id)
    values = {name: getattr(source, name) for name in SETTINGS_FIELDS}
    values.update(title=title, opens_at=None, closes_at=None)  # a new cohort gets new dates
    # FR33: a standard (or missing) notice is re-rendered for the new title; a notice the
    # lecturer wrote themselves is copied as it is.
    notice = source.data_notice.strip()
    if not notice or notice == render_data_notice(source.title, owner, source.retention_days):
        values["data_notice"] = render_data_notice(title, owner, source.retention_days)
    clone = Campaign(
        owner_lecturer_id=s.user.id, status=CS.DRAFT.value, settings_version=1, cloned_from_id=source.id, **values
    )
    s.session.add(clone)
    await s.session.flush()

    copied = CloneCopied(rubric=False, criteria=0, rubric_chunks=0, brief=False, brief_chunks=0, files=0)
    await _clone_rubric(s, source, clone, copied)
    await _clone_brief(s, source, clone, copied)
    await audit.record(
        s.session,
        s.ctx,
        "campaign.cloned",
        owner_lecturer_id=clone.owner_lecturer_id,
        campaign_id=clone.id,
        entity_type="campaign",
        entity_id=clone.id,
        payload={"from_campaign_id": str(source.id), "from_title": source.title, "title": title, **copied.model_dump()},
        ip=s.ip,
    )
    await s.session.refresh(clone)
    return clone, copied


# --------------------------------------------------------------------------- funding reads
async def live_investments_by_team(session: AsyncSession, campaign_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """Investments into each team that have not been withdrawn (staff context)."""
    reversal = aliased(LedgerEntry)
    rows = (
        await session.execute(
            select(LedgerEntry.team_id, func.count())
            .where(
                LedgerEntry.campaign_id == campaign_id,
                LedgerEntry.entry_type == EntryType.INVEST.value,
                ~exists().where(reversal.reversal_of == LedgerEntry.id),
            )
            .group_by(LedgerEntry.team_id)
        )
    ).all()
    return {r[0]: int(r[1]) for r in rows}


@dataclass(frozen=True)
class WalletProgress:
    wallet_id: uuid.UUID
    user_id: uuid.UUID
    kind: str
    opening_balance: int
    invested: int
    distinct_teams: int
    in_team: bool
    revoked: bool

    @property
    def balance(self) -> int:
        return self.opening_balance - self.invested


_WALLET_PROGRESS_SQL = text(
    """
    WITH net AS (
        SELECT e.wallet_id, e.team_id,
               SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END) AS amount
          FROM ledger_entries e
         WHERE e.campaign_id = :c
         GROUP BY e.wallet_id, e.team_id
    )
    SELECT w.id AS wallet_id, w.user_id, w.kind, w.opening_balance, w.revoked_at,
           COALESCE(SUM(n.amount), 0) AS invested,
           COUNT(n.team_id) FILTER (WHERE n.amount > 0) AS distinct_teams,
           EXISTS (SELECT 1 FROM team_members m JOIN teams t ON t.id = m.team_id
                    WHERE m.campaign_id = w.campaign_id AND m.user_id = w.user_id
                      AND m.removed_at IS NULL AND t.removed_at IS NULL) AS in_team
      FROM wallets w
      LEFT JOIN net n ON n.wallet_id = w.id
     WHERE w.campaign_id = :c
     GROUP BY w.id, w.user_id, w.kind, w.opening_balance, w.revoked_at, w.campaign_id
    """
)


async def wallet_progress(session: AsyncSession, campaign_id: uuid.UUID) -> dict[uuid.UUID, WalletProgress]:
    """Every wallet of the campaign with its derived balance and spread (staff context)."""
    rows = (await session.execute(_WALLET_PROGRESS_SQL, {"c": campaign_id})).all()
    return {
        r.wallet_id: WalletProgress(
            wallet_id=r.wallet_id,
            user_id=r.user_id,
            kind=r.kind,
            opening_balance=int(r.opening_balance),
            invested=int(r.invested),
            distinct_teams=int(r.distinct_teams),
            in_team=bool(r.in_team),
            revoked=r.revoked_at is not None,
        )
        for r in rows
    }


def required_allocations(campaign: Campaign, wallet: WalletProgress, active_teams: int, listed_teams: int) -> int:
    """FR15 minimum, capped by how many teams this wallet can actually back (SPEC 4.4):
    students cannot back their own team; investors do not see low-visibility teams (FR20)."""
    if wallet.kind == WalletKind.STUDENT:
        available = active_teams - (1 if wallet.in_team else 0)
    else:
        available = listed_teams
    return max(0, min(campaign.min_distinct_allocations, available))


# --------------------------------------------------------------------------- overview
@dataclass(frozen=True)
class _TeamFacts:
    teams: list[Team]
    members: dict[uuid.UUID, int]
    submitted: set[uuid.UUID]
    ready: set[uuid.UUID]


async def _team_facts(session: AsyncSession, campaign_id: uuid.UUID) -> _TeamFacts:
    teams = (
        (
            await session.execute(
                select(Team)
                .where(Team.campaign_id == campaign_id, Team.removed_at.is_(None))
                .order_by(func.lower(Team.name), Team.code)
            )
        )
        .scalars()
        .all()
    )
    members = await _count_map(
        session,
        select(TeamMember.team_id, func.count())
        .where(TeamMember.campaign_id == campaign_id, TeamMember.removed_at.is_(None))
        .group_by(TeamMember.team_id),
    )
    rows = (
        await session.execute(
            select(Submission.team_id, Submission.proposal_status).where(
                Submission.campaign_id == campaign_id, Submission.is_current.is_(True)
            )
        )
    ).all()
    active = {t.id for t in teams}
    submitted = {r[0] for r in rows if r[0] in active}
    ready = {r[0] for r in rows if r[0] in active and r[1] == ProcessingStatus.READY}
    return _TeamFacts(list(teams), members, submitted, ready)


def _wallet_completion(campaign: Campaign, wallets: Iterable[WalletProgress], facts: _TeamFacts) -> WalletCompletion:
    active_teams = len(facts.teams)
    listed = sum(1 for t in facts.teams if not t.low_visibility)
    counts = {WalletKind.STUDENT.value: [0, 0], WalletKind.INVESTOR.value: [0, 0]}
    for wallet in wallets:
        if wallet.revoked:
            continue
        bucket = counts.setdefault(wallet.kind, [0, 0])
        bucket[0] += 1
        if wallet.distinct_teams >= required_allocations(campaign, wallet, active_teams, listed):
            bucket[1] += 1
    total = sum(c[0] for c in counts.values())
    complete = sum(c[1] for c in counts.values())
    return WalletCompletion(
        total=total,
        complete=complete,
        percent=round(100 * complete / total) if total else 0,
        min_required=campaign.min_distinct_allocations,
        students=KindCompletion(total=counts["student"][0], complete=counts["student"][1]),
        investors=KindCompletion(total=counts["investor"][0], complete=counts["investor"][1]),
    )


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _checklist(campaign: Campaign, ready: lifecycle.Readiness, stats: OverviewStats) -> list[ChecklistItem]:
    """SPEC 5 overview checklist: rubric, brief, teams, investors (if enabled), submissions,
    closed, judged, published."""
    status = campaign.status
    closed = status in (CS.LOCKED, CS.REVIEW, CS.PUBLISHED, CS.ARCHIVED)
    published = status in (CS.PUBLISHED, CS.ARCHIVED) and campaign.published_at is not None

    def item(key: str, title: str, done: bool, hint: str, label: str, target: str) -> ChecklistItem:
        action = None if done or status == CS.ARCHIVED else StepAction(label=label, target=target)
        return ChecklistItem(key=key, title=title, done=done, hint=hint, action=action)

    if ready.rubric_confirmed:
        rubric_hint = f"{ready.criteria} {'criterion' if ready.criteria == 1 else 'criteria'} confirmed"
    elif ready.rubric_status:
        rubric_hint = "Check the parsed criteria and confirm them."
    else:
        rubric_hint = "Upload your marking rubric and confirm its criteria."
    items = [
        item("rubric", "Rubric confirmed", ready.rubric_confirmed, rubric_hint, "Open rubric", "rubric"),
        item(
            "brief",
            "Assignment brief uploaded",
            ready.brief_ready,
            "The Pitch Coach explains it to students." if ready.brief_ready else "Upload the assignment brief.",
            "Upload brief",
            "brief",
        ),
        item(
            "teams",
            "Teams formed",
            stats.teams > 0,
            f"{_plural(stats.teams, 'team')}, {_plural(stats.students, 'student')}"
            if stats.teams
            else "Form teams from student emails; each gets a private project room.",
            "Form a team",
            "teams",
        ),
    ]
    if campaign.external_investors_enabled:
        items.append(
            item(
                "investors",
                "External investors invited",
                stats.investors > 0,
                f"{_plural(stats.investors, 'investor')} invited" if stats.investors else "Invite alumni or industry guests.",
                "Invite investors",
                "investors",
            )
        )
    items += [
        item(
            "submissions",
            "Proposals submitted",
            stats.teams > 0 and stats.proposals_ready >= stats.teams,
            f"{stats.proposals_ready} of {_plural(stats.teams, 'team')} have a processed proposal",
            "View teams",
            "teams",
        ),
        item(
            "closed",
            "Campaign closed for judging",
            closed,
            "Submissions and investing are frozen." if closed else "Lock the campaign when the deadline passes.",
            "Open controls",
            "controls",
        ),
        item(
            "judged",
            "AI Judge run completed",
            ready.judge_ready,
            "Every score carries two verified quotations." if ready.judge_ready else "Runs after the campaign is locked.",
            "Go to judging",
            "judging",
        ),
        item(
            "published",
            "Awards confirmed and published",
            published,
            "Results are visible to participants." if published else "Nothing is published until you confirm it.",
            "Review awards",
            "awards",
        ),
    ]
    return items


def _step(key: str, title: str, text_: str, label: str, target: str) -> NextStep:
    return NextStep(key=key, title=title, text=text_, action=StepAction(label=label, target=target))


def _setup_step(campaign: Campaign, ready: lifecycle.Readiness, stats: OverviewStats) -> NextStep | None:
    if not ready.rubric_confirmed:
        return _step("rubric", "Confirm your marking rubric", "The Coach and the Judge both work from it.", "Open rubric", "rubric")
    if not ready.brief_ready:
        return _step("brief", "Upload the assignment brief", "The Pitch Coach explains it to students.", "Upload brief", "brief")
    if stats.teams == 0:
        return _step("teams", "Form your first team", "Teams are created from student emails and get a project room straight away.", "Form a team", "teams")
    if campaign.external_investors_enabled and stats.investors == 0:
        return _step("investors", "Invite your investors", "Alumni and industry guests need a wallet before they can back anyone.", "Invite investors", "investors")
    return None


def _next_step(campaign: Campaign, ready: lifecycle.Readiness, stats: OverviewStats) -> NextStep | None:
    """The one thing the lecturer should do next."""
    status = campaign.status
    if status == CS.DRAFT:
        return _setup_step(campaign, ready, stats) or _step(
            "open", "Open the campaign", "Students can then upload their work and use the Pitch Coach.", "Open campaign", "controls"
        )
    if status == CS.OPEN:
        if stats.teams == 0:
            return _setup_step(campaign, ready, stats)
        missing = stats.teams - stats.proposals_ready
        if missing > 0:
            return _step(
                "submissions",
                "Waiting for proposals",
                f"{_plural(missing, 'team')} still need{'s' if missing == 1 else ''} to upload a proposal. "
                "You can start the investment window at any time.",
                "View teams",
                "teams",
            )
        return _step("funding", "Start the investment window", "Every team has a proposal in.", "Open controls", "controls")
    if status == CS.FUNDING:
        if campaign.external_investors_enabled and stats.investors == 0:
            return _setup_step(campaign, ready, stats)
        left = days_left(campaign)
        when = f"{_plural(left, 'day')} left before the planned close. " if left is not None else ""
        return _step(
            "lock",
            "Close the campaign when the deadline passes",
            when + "Investing stops and the AI Judge unlocks.",
            "Open controls",
            "controls",
        )
    if status == CS.LOCKED:
        if not ready.judge_ready:
            return _step(
                "judge",
                "Run the AI Judge",
                f"{_plural(stats.proposals_ready, 'proposal')} are locked and ready to be scored against the rubric.",
                "Go to judging",
                "judging",
            )
        return _step("review", "Start the review", "Check the cited evidence behind every score.", "Open controls", "controls")
    if status == CS.REVIEW:
        return _step(
            "awards",
            "Confirm and publish the awards",
            "The AI ranking is only a proposal. Review the evidence, adjust if needed, then publish.",
            "Review awards",
            "awards",
        )
    if status == CS.PUBLISHED:
        return _step("archive", "Archive when the semester ends", "Archiving keeps a read-only record of this cohort.", "Open controls", "controls")
    return _step("clone", "Start a new cohort", "Reuse this campaign's settings, rubric and brief.", "Clone campaign", "clone")


async def build_overview(s: Scope, campaign: Campaign) -> CampaignOverview:
    """GET /campaigns/{id}/overview for the owning lecturer."""
    facts = await _team_facts(s.session, campaign.id)
    totals = await campaign_totals(s.session, campaign.id)
    investments = await live_investments_by_team(s.session, campaign.id)
    wallets = list((await wallet_progress(s.session, campaign.id)).values())
    ready = await lifecycle.readiness(s.session, campaign.id)
    active_wallets = [w for w in wallets if not w.revoked]
    investor_wallets = [w for w in active_wallets if w.kind == WalletKind.INVESTOR]
    stats = OverviewStats(
        teams=len(facts.teams),
        students=sum(facts.members.get(t.id, 0) for t in facts.teams),
        investors=len(investor_wallets),
        raised=totals.campaign_total or 0,
        investments=sum(investments.get(t.id, 0) for t in facts.teams),
        proposals_ready=len(facts.ready),
        submissions=len(facts.submitted),
        unspent=sum(w.balance for w in active_wallets),
        investor_unspent=sum(w.balance for w in investor_wallets),
    )
    funding = [
        TeamFunding(
            team_id=t.id,
            name=t.name,
            code=t.code,
            color_index=t.color_index,
            low_visibility=t.low_visibility,
            total=totals.total_for(t.id) or 0,
            backers=(totals.teams[t.id].backers or 0) if t.id in totals.teams else 0,
            investments=investments.get(t.id, 0),
        )
        for t in facts.teams
    ]
    checklist = _checklist(campaign, ready, stats)
    return CampaignOverview(
        campaign_id=campaign.id,
        title=campaign.title,
        status=campaign.status,
        status_label=STATUS_LABEL.get(campaign.status, campaign.status),
        days_left=days_left(campaign),
        opens_at=campaign.opens_at,
        closes_at=campaign.closes_at,
        stats=stats,
        checklist=checklist,
        checklist_done=sum(1 for i in checklist if i.done),
        checklist_total=len(checklist),
        funding_by_team=funding,
        wallet_completion=_wallet_completion(campaign, wallets, facts),
        next_step=_next_step(campaign, ready, stats),
    )
