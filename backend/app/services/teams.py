"""Teams, members, project rooms and pitch cards (FR5, FR6, FR16, FR19, FR20; SPEC 4.3).

Rules this module applies
  * The lecturer forms a team from university emails (FR5). Missing student accounts are
    created and invited; every member gets a student wallet (FR13). The first email is the lead.
  * A student belongs to at most one team per campaign (FR5) - checked here for a clear
    message and guaranteed by a partial unique index on team_members.
  * Team codes T01, T02 ... are never reused, even after a team is removed, so the anonymised
    display "Team T04" always means the same team (FR19).
  * Removing a team refunds every live investment INTO it with mirrored REVERSAL rows
    (the ledger is append-only, IR 3.6.3) and ends its memberships. Former members keep
    their wallet (FR13: one wallet per participant per campaign) and the investments they
    made in other teams; they can join another team (lecturer or join code), which reuses
    that same wallet. The wallet is never revoked here, because the join-code flow would
    have no way to give a revoked student wallet back.
  * Only members edit the pitch card (FR16) and switch on low visibility (FR20); only the
    lecturer names and manages teams.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.deps import Scope
from app.core import audit, events
from app.core.errors import AppError, Conflict, NotFound
from app.core.security import new_join_code
from app.db.enums import EntryType, ProcessingStatus, Role, TeamRole, WalletKind
from app.db.models import Campaign, LedgerEntry, Submission, Team, TeamMember, User, Wallet
from app.schemas.teams import (
    MAX_TEAM_SIZE,
    InviteOut,
    LowVisibilityOut,
    LowVisibilityRequest,
    MemberOut,
    PitchCard,
    PitchUpdate,
    RoomCampaign,
    RoomMember,
    RoomPermissions,
    SubmissionStatus,
    TeamFormRequest,
    TeamFundingOut,
    TeamRemoveResult,
    TeamRoom,
    TeamRow,
)
from app.services.access import (
    COACH_STATES,
    STATUS_LABEL,
    TEAM_EDIT_STATES,
    UPLOAD_STATES,
    load_campaign,
    load_team,
    require_lecturer,
    require_status,
    require_team_member,
    require_team_member_or_lecturer,
)
from app.services.accounts import InviteResult, ensure_user, invite_user, require_student_email
from app.services.campaigns import days_left, lecturer_name, live_investments_by_team
from app.services.funding import campaign_totals
from app.services.lifecycle import lock_campaign

TEAM_PALETTE_SIZE = 8  # colour slots the interface cycles through for team avatars
JOIN_CODE_ATTEMPTS = 5
_CODE_RE = re.compile(r"^T(\d+)$")
# Members in joining order; the id makes the order total even if two timestamps tie.
MEMBER_ORDER = (TeamMember.joined_at, TeamMember.id)


# --------------------------------------------------------------------------- shared helpers
def invite_out(result: InviteResult, full_name: str) -> InviteOut:
    return InviteOut(
        user_id=result.user_id,
        email=result.email,
        full_name=full_name,
        created=result.created,
        needs_activation=result.needs_activation,
        dev_link=result.dev_link,
    )


async def ensure_member_wallet(session: AsyncSession, campaign: Campaign, user_id: uuid.UUID) -> Wallet:
    """Every team member holds a student wallet (FR13). An existing wallet is reused, so a
    student who changes team keeps one balance and one ledger history; a wallet that was
    somehow revoked is reinstated, because a team member must be able to invest.

    Must run in a staff context (lecturer or SecurityContext.system): row-level security
    does not let participants create wallets."""
    wallet = (
        await session.execute(select(Wallet).where(Wallet.campaign_id == campaign.id, Wallet.user_id == user_id))
    ).scalar_one_or_none()
    if wallet is None:
        wallet = Wallet(
            campaign_id=campaign.id,
            user_id=user_id,
            owner_lecturer_id=campaign.owner_lecturer_id,
            kind=WalletKind.STUDENT.value,
            opening_balance=campaign.student_opening_balance,
        )
        session.add(wallet)
    elif wallet.revoked_at is not None:
        wallet.revoked_at = None
    await session.flush()
    return wallet


async def _next_team_number(session: AsyncSession, campaign_id: uuid.UUID) -> int:
    """Highest T-number ever used in the campaign (removed teams included) plus one."""
    codes = (await session.execute(select(Team.code).where(Team.campaign_id == campaign_id))).scalars().all()
    numbers = [int(match.group(1)) for code in codes if (match := _CODE_RE.match(code))]
    return max(numbers, default=0) + 1


async def _save_with_new_join_code(s: Scope, team: Team) -> None:
    """Give the team a fresh join code and save it.

    Join codes are unique across ALL campaigns, and row-level security hides other
    lecturers' teams, so only the database can see a clash. Each attempt runs in a
    SAVEPOINT: a clash rolls back that attempt alone and a new code is tried."""
    for attempt in range(1, JOIN_CODE_ATTEMPTS + 1):
        team.join_code = new_join_code()
        try:
            async with s.session.begin_nested():
                s.session.add(team)
                await s.session.flush()
            return
        except IntegrityError as exc:
            if "uq_teams_join_code" not in str(exc.orig) or attempt == JOIN_CODE_ATTEMPTS:
                raise


async def _require_unique_name(
    session: AsyncSession, campaign_id: uuid.UUID, name: str, *, except_team: uuid.UUID | None = None
) -> None:
    stmt = select(Team.id).where(
        Team.campaign_id == campaign_id, Team.removed_at.is_(None), func.lower(Team.name) == name.lower()
    )
    if except_team is not None:
        stmt = stmt.where(Team.id != except_team)
    if (await session.execute(stmt.limit(1))).first() is not None:
        raise Conflict(f"A team called '{name}' already exists in this campaign.", code="TEAM_NAME_TAKEN", field="name")


async def _ensure_student(s: Scope, email: str, field: str) -> tuple[User, bool]:
    try:
        return await ensure_user(s, email=email, role=Role.STUDENT.value)
    except Conflict as exc:  # e.g. the address belongs to a lecturer or investor account
        exc.field = field
        raise


async def _require_not_in_team(session: AsyncSession, campaign: Campaign, people: Sequence[tuple[User, str]]) -> None:
    """FR5: at most one team per campaign. The error names the team the student is in."""
    ids = [user.id for user, _ in people]
    rows = (
        await session.execute(
            select(TeamMember.user_id, Team.name)
            .join(Team, Team.id == TeamMember.team_id)
            .where(
                TeamMember.campaign_id == campaign.id,
                TeamMember.user_id.in_(ids),
                TeamMember.removed_at.is_(None),
                Team.removed_at.is_(None),
            )
        )
    ).all()
    taken = {r.user_id: r.name for r in rows}
    for user, field in people:
        if user.id in taken:
            raise Conflict(
                f"{user.email} is already in team '{taken[user.id]}' in this campaign. "
                "A student can belong to only one team per campaign.",
                code="ALREADY_IN_TEAM",
                field=field,
                details={"email": user.email, "team_name": taken[user.id]},
            )


async def _net_stake(session: AsyncSession, campaign_id: uuid.UUID, user_id: uuid.UUID, team_id: uuid.UUID) -> int:
    """Virtual dollars this user's wallet currently holds in the team (INVEST minus REVERSAL)."""
    signed = case((LedgerEntry.entry_type == EntryType.INVEST.value, LedgerEntry.amount), else_=-LedgerEntry.amount)
    value = (
        await session.execute(
            select(func.coalesce(func.sum(signed), 0))
            .join(Wallet, Wallet.id == LedgerEntry.wallet_id)
            .where(Wallet.campaign_id == campaign_id, Wallet.user_id == user_id, LedgerEntry.team_id == team_id)
        )
    ).scalar_one()
    return int(value)


async def _active_members(session: AsyncSession, team_id: uuid.UUID) -> list[TeamMember]:
    return list(
        (
            await session.execute(
                select(TeamMember)
                .where(TeamMember.team_id == team_id, TeamMember.removed_at.is_(None))
                .order_by(*MEMBER_ORDER)
            )
        )
        .scalars()
        .all()
    )


async def _add_membership(s: Scope, campaign: Campaign, team: Team, user_id: uuid.UUID, *, lead: bool) -> None:
    s.session.add(
        TeamMember(
            team_id=team.id,
            user_id=user_id,
            campaign_id=campaign.id,
            owner_lecturer_id=campaign.owner_lecturer_id,
            role_in_team=TeamRole.LEAD.value if lead else TeamRole.MEMBER.value,
            # clock_timestamp(), not the column default now(): now() is fixed for the whole
            # transaction, so members added in one request would tie and lose the order the
            # lecturer listed them in (used for display and for choosing the next lead).
            joined_at=func.clock_timestamp(),
        )
    )
    await s.session.flush()
    await ensure_member_wallet(s.session, campaign, user_id)


async def _invite_member(s: Scope, campaign: Campaign, team: Team, user: User, created: bool) -> InviteOut:
    lecturer = await lecturer_name(s.session, campaign.owner_lecturer_id)
    result = await invite_user(
        s,
        user,
        created=created,
        headline=f"You are in team {team.name} - {campaign.title}",
        body=(
            f'{lecturer} has added you to team "{team.name}" ({team.code}) in the PitchFund campaign '
            f'"{campaign.title}". Your team has a private project room where you upload your proposal, '
            "slides and pitch video, edit your pitch card and ask the Pitch Coach for feedback."
        ),
        payload={"campaign_id": str(campaign.id), "team_id": str(team.id)},
    )
    return invite_out(result, user.full_name)


async def _team_audit(s: Scope, team: Team, action: str, payload: dict[str, object]) -> None:
    await audit.record(
        s.session,
        s.ctx,
        action,
        owner_lecturer_id=team.owner_lecturer_id,
        campaign_id=team.campaign_id,
        entity_type="team",
        entity_id=team.id,
        payload={"team": team.name, "code": team.code, **payload},
        ip=s.ip,
    )


async def _load_for_lecturer(s: Scope, team_id: uuid.UUID, action: str) -> tuple[Team, Campaign]:
    """Team plus its campaign (row locked), for lecturer team management in draft/open/funding."""
    team = await load_team(s, team_id)
    campaign = await lock_campaign(s, team.campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, TEAM_EDIT_STATES, action)
    return team, campaign


# --------------------------------------------------------------------------- lecturer table
def _submission_status(r: Any) -> SubmissionStatus:
    """`r` is a row with the columns selected in _current_submissions."""
    return SubmissionStatus(
        submission_id=r.id,
        version_no=r.version_no,
        proposal=r.proposal_storage_key is not None or r.proposal_status != ProcessingStatus.NONE,
        proposal_filename=r.proposal_filename,
        proposal_status=r.proposal_status,
        proposal_word_count=r.proposal_word_count,
        slides=r.slides_storage_key is not None,
        slides_filename=r.slides_filename,
        video=bool(r.video_url),
        submitted_at=r.submitted_at,
    )


async def _current_submissions(session: AsyncSession, team_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, SubmissionStatus]:
    """Current version per team (FR8). Only status columns are read, never the proposal text."""
    if not team_ids:
        return {}
    rows = (
        await session.execute(
            select(
                Submission.id,
                Submission.team_id,
                Submission.version_no,
                Submission.proposal_filename,
                Submission.proposal_storage_key,
                Submission.proposal_status,
                Submission.proposal_word_count,
                Submission.slides_filename,
                Submission.slides_storage_key,
                Submission.video_url,
                Submission.submitted_at,
            ).where(Submission.team_id.in_(team_ids), Submission.is_current.is_(True))
        )
    ).all()
    return {r.team_id: _submission_status(r) for r in rows}


async def _members_by_team(session: AsyncSession, team_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[MemberOut]]:
    if not team_ids:
        return {}
    rows = (
        await session.execute(
            select(TeamMember, User)
            .join(User, User.id == TeamMember.user_id)
            .where(TeamMember.team_id.in_(team_ids), TeamMember.removed_at.is_(None))
            .order_by(*MEMBER_ORDER)
        )
    ).all()
    members: dict[uuid.UUID, list[MemberOut]] = {}
    for membership, user in rows:
        members.setdefault(membership.team_id, []).append(
            MemberOut(
                user_id=user.id,
                full_name=user.full_name,
                email=user.email,
                role_in_team=membership.role_in_team,
                activated=user.password_hash is not None,
                email_verified=user.email_verified_at is not None,
                joined_at=membership.joined_at,
            )
        )
    for team_members in members.values():  # team lead first, then in joining order
        team_members.sort(key=lambda m: m.role_in_team != TeamRole.LEAD)
    return members


async def team_rows(
    s: Scope, campaign: Campaign, *, team_ids: Sequence[uuid.UUID] | None = None, include_removed: bool = False
) -> list[TeamRow]:
    """Rows of the lecturer's team table (SPEC 5): members with activation state, current
    submission status, and funding (totals and backers from campaign_team_totals)."""
    stmt = select(Team).where(Team.campaign_id == campaign.id)
    if team_ids is not None:
        stmt = stmt.where(Team.id.in_(team_ids))
    if not include_removed:
        stmt = stmt.where(Team.removed_at.is_(None))
    teams = (
        (await s.session.execute(stmt.order_by(Team.created_at, Team.code).execution_options(populate_existing=True)))
        .scalars()
        .all()
    )
    ids = [t.id for t in teams]
    members = await _members_by_team(s.session, ids)
    submissions = await _current_submissions(s.session, ids)
    totals = await campaign_totals(s.session, campaign.id)
    investments = await live_investments_by_team(s.session, campaign.id)
    rows: list[TeamRow] = []
    for team in teams:
        team_totals = totals.teams.get(team.id)
        rows.append(
            TeamRow(
                id=team.id,
                name=team.name,
                code=team.code,
                join_code=team.join_code,
                idea=team.idea,
                color_index=team.color_index,
                low_visibility=team.low_visibility,
                created_at=team.created_at,
                removed_at=team.removed_at,
                members=members.get(team.id, []),
                submission=submissions.get(team.id),
                funding=TeamFundingOut(
                    total=team_totals.total if team_totals else None,
                    backers=team_totals.backers if team_totals else None,
                    investments=investments.get(team.id, 0),
                ),
            )
        )
    return rows


async def team_row(s: Scope, campaign: Campaign, team: Team) -> TeamRow:
    return (await team_rows(s, campaign, team_ids=[team.id], include_removed=True))[0]


# --------------------------------------------------------------------------- forming and removing
async def form_team(s: Scope, campaign_id: uuid.UUID, body: TeamFormRequest) -> tuple[Team, Campaign, list[InviteOut]]:
    """POST /campaigns/{id}/teams. The campaign row is locked so two forms cannot take the
    same team code."""
    campaign = await lock_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, TEAM_EDIT_STATES, "form teams")
    for index, email in enumerate(body.member_emails):
        require_student_email(email, field=f"member_emails.{index}")
    await _require_unique_name(s.session, campaign.id, body.name)
    people = [await _ensure_student(s, email, f"member_emails.{i}") for i, email in enumerate(body.member_emails)]
    await _require_not_in_team(s.session, campaign, [(user, f"member_emails.{i}") for i, (user, _) in enumerate(people)])

    number = await _next_team_number(s.session, campaign.id)
    team = Team(
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        name=body.name,
        code=f"T{number:02d}",
        idea=body.idea,
        summary="",
        highlights=[],
        color_index=(number - 1) % TEAM_PALETTE_SIZE,
        created_by=s.user.id,
    )
    await _save_with_new_join_code(s, team)
    invites: list[InviteOut] = []
    for position, (user, created) in enumerate(people):
        await _add_membership(s, campaign, team, user.id, lead=position == 0)
        invites.append(await _invite_member(s, campaign, team, user, created))
    await _team_audit(
        s,
        team,
        "team.formed",
        {"members": [user.email for user, _ in people], "accounts_created": sum(1 for _, created in people if created)},
    )
    return team, campaign, invites


async def _refund_investments_into(s: Scope, team: Team) -> tuple[int, int]:
    """Mirror every live INVEST into the team with a REVERSAL row (append-only ledger).
    The ledger trigger re-checks that each reversal mirrors its investment exactly."""
    reversal = aliased(LedgerEntry)
    live = (
        (
            await s.session.execute(
                select(LedgerEntry)
                .where(
                    LedgerEntry.team_id == team.id,
                    LedgerEntry.entry_type == EntryType.INVEST.value,
                    ~exists().where(reversal.reversal_of == LedgerEntry.id),
                )
                .order_by(LedgerEntry.created_at)
            )
        )
        .scalars()
        .all()
    )
    for entry in live:
        s.session.add(
            LedgerEntry(
                wallet_id=entry.wallet_id,
                team_id=entry.team_id,
                campaign_id=entry.campaign_id,
                owner_lecturer_id=entry.owner_lecturer_id,
                amount=entry.amount,
                entry_type=EntryType.REVERSAL.value,
                reversal_of=entry.id,
                actor_user_id=s.user.id,
                note="Refund: the team was removed by the lecturer",
            )
        )
    await s.session.flush()
    return len(live), sum(entry.amount for entry in live)


async def remove_team(s: Scope, team_id: uuid.UUID) -> TeamRemoveResult:
    """DELETE /teams/{id}: soft delete before the campaign locks, refunding its backers."""
    team, campaign = await _load_for_lecturer(s, team_id, "remove a team")
    refunded, amount = await _refund_investments_into(s, team)
    now = datetime.now(UTC)
    members = await _active_members(s.session, team.id)
    for membership in members:
        membership.removed_at = now
    team.removed_at = now
    await s.session.flush()
    await _team_audit(
        s,
        team,
        "team.removed",
        {
            "refunded_investments": refunded,
            "refunded_amount": amount,
            "members": [str(m.user_id) for m in members],
        },
    )
    await events.publish(
        s.session, campaign.id, "funding", {"team_id": str(team.id), "change": "team_removed", "refunds": refunded}
    )
    return TeamRemoveResult(
        team_id=team.id, name=team.name, refunded_investments=refunded, refunded_amount=amount, members_removed=len(members)
    )


async def rename_team(s: Scope, team_id: uuid.UUID, name: str) -> tuple[Team, Campaign]:
    """Team names are the lecturer's to set (SPEC 4.3)."""
    team, campaign = await _load_for_lecturer(s, team_id, "rename a team")
    if team.name == name:
        return team, campaign
    await _require_unique_name(s.session, campaign.id, name, except_team=team.id)
    old = team.name
    team.name = name
    await s.session.flush()
    await _team_audit(s, team, "team.renamed", {"old_name": old})
    return team, campaign


# --------------------------------------------------------------------------- members
async def add_member(s: Scope, team_id: uuid.UUID, email: str) -> tuple[Team, Campaign, InviteOut]:
    team, campaign = await _load_for_lecturer(s, team_id, "change team members")
    require_student_email(email)
    active = await _active_members(s.session, team.id)
    if len(active) >= MAX_TEAM_SIZE:
        raise Conflict(f"This team already has the maximum of {MAX_TEAM_SIZE} members.", code="TEAM_FULL", field="email")
    user, created = await _ensure_student(s, email, "email")
    if any(m.user_id == user.id for m in active):
        raise Conflict(f"{user.email} is already a member of this team.", code="ALREADY_MEMBER", field="email")
    await _require_not_in_team(s.session, campaign, [(user, "email")])
    stake = await _net_stake(s.session, campaign.id, user.id, team.id)
    if stake > 0:
        raise Conflict(
            f"{user.email} has V${stake:,} invested in this team. They must withdraw it before joining, "
            "because a team cannot invest in itself.",
            code="INVESTED_IN_TEAM",
            field="email",
        )
    await _add_membership(s, campaign, team, user.id, lead=not active)
    invite = await _invite_member(s, campaign, team, user, created)
    await _team_audit(s, team, "team.member_added", {"user_id": str(user.id), "email": user.email})
    return team, campaign, invite


async def remove_member(s: Scope, team_id: uuid.UUID, user_id: uuid.UUID) -> tuple[Team, Campaign]:
    team, campaign = await _load_for_lecturer(s, team_id, "change team members")
    members = await _active_members(s.session, team.id)
    leaving = next((m for m in members if m.user_id == user_id), None)
    if leaving is None:
        raise NotFound("That student is not a member of this team.")
    leaving.removed_at = datetime.now(UTC)
    promoted: uuid.UUID | None = None
    remaining = [m for m in members if m.user_id != user_id]
    if leaving.role_in_team == TeamRole.LEAD and remaining:
        remaining[0].role_in_team = TeamRole.LEAD.value  # the longest-standing member takes over
        promoted = remaining[0].user_id
    await s.session.flush()
    await _team_audit(
        s,
        team,
        "team.member_removed",
        {"user_id": str(user_id), "new_lead": str(promoted) if promoted else None},
    )
    return team, campaign


async def regenerate_join_code(s: Scope, team_id: uuid.UUID) -> Team:
    """A leaked join code can be replaced; the old one stops working immediately."""
    team, _ = await _load_for_lecturer(s, team_id, "change join codes")
    await _save_with_new_join_code(s, team)
    await _team_audit(s, team, "team.join_code_regenerated", {})
    return team


# --------------------------------------------------------------------------- project room
async def team_room(s: Scope, team_id: uuid.UUID) -> TeamRoom:
    """FR6: the room is visible to the team's members and the owning lecturer only."""
    team = await require_team_member_or_lecturer(s, team_id)
    campaign = await load_campaign(s, team.campaign_id)
    rows = (
        await s.session.execute(
            select(TeamMember, User)
            .join(User, User.id == TeamMember.user_id)
            .where(TeamMember.team_id == team.id, TeamMember.removed_at.is_(None))
            .order_by(*MEMBER_ORDER)
        )
    ).all()
    members = [
        RoomMember(
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            role_in_team=membership.role_in_team,
            is_me=user.id == s.user.id,
            activated=user.password_hash is not None,
        )
        for membership, user in rows
    ]
    members.sort(key=lambda m: m.role_in_team != TeamRole.LEAD)
    is_member = s.user.role == "student"
    status = campaign.status
    return TeamRoom(
        team_id=team.id,
        name=team.name,
        code=team.code,
        join_code=team.join_code,
        color_index=team.color_index,
        low_visibility=team.low_visibility,
        viewer_role=s.user.role,
        pitch=_pitch_card(team),
        members=members,
        campaign=RoomCampaign(
            id=campaign.id,
            title=campaign.title,
            status=status,
            status_label=STATUS_LABEL.get(status, status),
            opens_at=campaign.opens_at,
            closes_at=campaign.closes_at,
            days_left=days_left(campaign),
            lecturer_name=await lecturer_name(s.session, campaign.owner_lecturer_id),
            anonymised_display=campaign.anonymised_display,
            external_investors_enabled=campaign.external_investors_enabled,
        ),
        submission=(await _current_submissions(s.session, [team.id])).get(team.id),
        permissions=RoomPermissions(
            can_edit_pitch=is_member and status in TEAM_EDIT_STATES,
            can_set_low_visibility=is_member and status in TEAM_EDIT_STATES,
            can_upload=is_member and status in UPLOAD_STATES,
            can_use_coach=is_member and status in COACH_STATES,
            can_manage_team=not is_member and status in TEAM_EDIT_STATES,
        ),
    )


def _pitch_card(team: Team) -> PitchCard:
    return PitchCard(idea=team.idea, summary=team.summary, highlights=list(team.highlights), updated_at=team.updated_at)


async def update_pitch(s: Scope, team_id: uuid.UUID, body: PitchUpdate) -> PitchCard:
    """PATCH /teams/{id}/pitch: members edit the one-screen card (FR16) until the campaign locks."""
    team = await require_team_member(s, team_id)
    campaign = await load_campaign(s, team.campaign_id)
    require_status(campaign, TEAM_EDIT_STATES, "edit the pitch card")
    sent = body.model_dump(exclude_unset=True)
    empty: dict[str, object] = {"idea": "", "summary": "", "highlights": []}
    new_values = {name: (empty[name] if value is None else value) for name, value in sent.items()}
    changed = sorted(name for name, value in new_values.items() if getattr(team, name) != value)
    if changed:
        for name in changed:
            setattr(team, name, new_values[name])
        await s.session.flush()
        await _team_audit(s, team, "team.pitch_updated", {"fields": changed})
        await s.session.refresh(team)
    return _pitch_card(team)


async def set_low_visibility(s: Scope, team_id: uuid.UUID, body: LowVisibilityRequest) -> LowVisibilityOut:
    """FR20: a team may ask to be hidden from external investors. The lecturer sees a badge
    and the audit log keeps the reason."""
    team = await require_team_member(s, team_id)
    campaign = await load_campaign(s, team.campaign_id)
    require_status(campaign, TEAM_EDIT_STATES, "change your team's visibility")
    reason = (body.reason or "").strip() or None
    if body.enabled and not reason:
        raise AppError(
            "Tell your lecturer briefly why your team wants low visibility.",
            code="REASON_REQUIRED",
            field="reason",
            status_code=422,
        )
    if team.low_visibility == body.enabled:
        return LowVisibilityOut(team_id=team.id, low_visibility=team.low_visibility, changed=False)
    team.low_visibility = body.enabled
    await s.session.flush()
    await _team_audit(s, team, "team.low_visibility_changed", {"enabled": body.enabled, "reason": reason})
    return LowVisibilityOut(team_id=team.id, low_visibility=body.enabled, changed=True)
