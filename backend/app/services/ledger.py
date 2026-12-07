"""Investing and withdrawing virtual dollars, plus the wallet and ledger read views
(FR13-FR15, FR31, NFR2).

Three layers protect every wallet (IR 3.6.3, Figure 53):
  1. this service pre-checks each request and explains a refusal in plain English, with a
     stable error code the frontend can switch on;
  2. the database trigger pf_ledger_validate() re-checks the same rules inside the
     inserting transaction, so a bug here can never overdraw a wallet;
  3. the ledger is append-only: a withdrawal is a new REVERSAL row, never an edit.

Concurrency (NFR2): money movements on one wallet are serialised by a transaction-scoped
advisory lock taken BEFORE the balance is read, so the friendly pre-check sees the same
balance the trigger will see (see `_lock_wallet` for why this is not SELECT ... FOR UPDATE).
Lock order is always: wallet advisory lock -> wallet row (trigger) -> audit chain lock
(audit.record runs last), which keeps us deadlock-free against other writers.

Error codes (all with a plain-English `message`):
    FUNDING_CLOSED  INVALID_AMOUNT  TEAM_NOT_FOUND  SELF_INVESTMENT  WALLET_NOT_FOUND
    WALLET_REVOKED  INVESTORS_DISABLED  INSUFFICIENT_BALANCE  CAP_EXCEEDED
    ENTRY_NOT_FOUND  NOT_AN_INVESTMENT  ALREADY_WITHDRAWN
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core import audit, events
from app.core.context import Scope
from app.core.errors import AppError, Conflict, Forbidden, InvalidState, NotFound, translate_db_error
from app.db.enums import CampaignStatus, EntryType
from app.db.models import Campaign, LedgerEntry, Team, TeamMember, User, Wallet
from app.schemas.wallets import (
    CampaignWalletRow,
    CampaignWallets,
    CampaignWalletTotals,
    LedgerActionResult,
    LedgerPage,
    LedgerRow,
    MyWallet,
    TeamFundingSnapshot,
    WalletEntry,
    WalletHolding,
    WalletSummary,
)
from app.services.access import (
    INVEST_STATES,
    STATUS_LABEL,
    load_campaign,
    my_wallet,
    require_lecturer,
    require_participant,
    require_status,
)
from app.services.audit_trail import csv_safe
from app.services.funding import WalletState, campaign_totals, wallet_state
from app.services.visibility import Viewer, team_display_name, team_listed_for, viewer_from_scope

# Withdrawals mirror the trigger: possible while the campaign is open or funding (SPEC 4.4).
WITHDRAW_STATES = (CampaignStatus.OPEN, CampaignStatus.FUNDING)

# Advisory-lock namespace (first key of pg_advisory_xact_lock(int, int)).
# 4242 is used by audit_append() for the hash chain (migrations/security_sql.py).
WALLET_LOCK_NS = 4243

MONEY_ROLES = ("student", "investor")


# =============================================================================
# Small shared helpers (also used by services.pitches, services.integrity, services.teams,
# services.auth and services.pulse)
# =============================================================================
def format_vd(amount: int) -> str:
    """Money as the interface writes it, e.g. V$1,250."""
    return f"V${amount:,}"


def status_label(campaign: Campaign) -> str:
    return STATUS_LABEL.get(campaign.status, campaign.status)


async def require_campaign_viewer(s: Scope, campaign_id: uuid.UUID) -> Campaign:
    """A participant of the campaign (student or external investor) or its owning lecturer.

    Same rule as access.require_participant, except that an investor whose campaign has
    external investors switched off gets the stable code INVESTORS_DISABLED (FR20)."""
    campaign = await load_campaign(s, campaign_id)
    if s.user.role == "investor" and campaign_id in s.ctx.campaign_ids and not campaign.external_investors_enabled:
        raise Forbidden(
            "External investors are not enabled for this campaign, so investor accounts cannot take part.",
            code="INVESTORS_DISABLED",
        )
    return await require_participant(s, campaign_id)


async def net_stake(session: AsyncSession, campaign_id: uuid.UUID, user_id: uuid.UUID, team_id: uuid.UUID) -> int:
    """Virtual dollars this user's wallet currently holds in the team (INVEST minus REVERSAL).
    Used before someone joins a team: a team cannot invest in itself (FR14)."""
    signed = case((LedgerEntry.entry_type == EntryType.INVEST.value, LedgerEntry.amount), else_=-LedgerEntry.amount)
    value = (
        await session.execute(
            select(func.coalesce(func.sum(signed), 0))
            .join(Wallet, Wallet.id == LedgerEntry.wallet_id)
            .where(Wallet.campaign_id == campaign_id, Wallet.user_id == user_id, LedgerEntry.team_id == team_id)
        )
    ).scalar_one()
    return int(value)


async def campaign_teams(s: Scope, campaign_id: uuid.UUID, *, include_removed: bool = False) -> list[Team]:
    """Teams of the campaign ordered by code. Removed teams are left out unless asked for
    (wallet history still needs their names)."""
    stmt = select(Team).where(Team.campaign_id == campaign_id).order_by(Team.code)
    if not include_removed:
        stmt = stmt.where(Team.removed_at.is_(None))
    return list((await s.session.execute(stmt)).scalars())


def teams_available_to(viewer: Viewer, teams: Iterable[Team]) -> int:
    """Teams this viewer could back: listed for them (FR20) and not their own (FR14)."""
    return sum(1 for team in teams if team_listed_for(viewer, team) and not viewer.owns(team.id))


def min_required(campaign: Campaign, available: int) -> int:
    """FR15 minimum distinct allocations, capped by the teams actually available
    (SPEC 4.4): nobody can be asked to back more teams than they are allowed to see."""
    return max(0, min(campaign.min_distinct_allocations, available))


def summarise_wallet(state: WalletState, required: int) -> WalletSummary:
    return WalletSummary(
        wallet_id=state.wallet_id,
        kind=state.kind,
        opening=state.opening_balance,
        invested=state.invested,
        balance=state.balance,
        distinct_teams=state.distinct_teams,
        min_required=required,
        complete=state.complete(required),
        revoked=state.revoked,
    )


def closed_window_note(campaign: Campaign) -> str:
    """Why investing is not possible in the campaign's current state."""
    if campaign.status in (CampaignStatus.DRAFT, CampaignStatus.OPEN):
        return (
            f"Investing has not started yet: the campaign is {status_label(campaign).lower()}. "
            "It opens when your lecturer starts the funding window."
        )
    return f"Investing is closed: the campaign is {status_label(campaign).lower()}."


def investing_note(campaign: Campaign, state: WalletState | None, role: str) -> str | None:
    """Why the viewer cannot invest anywhere right now, or None when they can."""
    if role not in MONEY_ROLES:
        return "Lecturers watch the funding round; only students and investors hold wallets."
    if campaign.status != CampaignStatus.FUNDING:
        return closed_window_note(campaign)
    if state is None:
        return "You do not have a wallet in this campaign."
    if state.revoked:
        return "Your wallet for this campaign has been withdrawn by the lecturer."
    if state.balance <= 0:
        return f"You have placed your whole wallet of {format_vd(state.opening_balance)}."
    return None


async def viewer_wallet_state(s: Scope, campaign_id: uuid.UUID) -> WalletState | None:
    """The signed-in participant's wallet in this campaign (None for lecturers)."""
    if s.user.role not in MONEY_ROLES:
        return None
    wallet = await my_wallet(s, campaign_id)
    return await wallet_state(s.session, wallet.id) if wallet else None


# =============================================================================
# Pre-checks (each raises a friendly AppError with a stable code)
# =============================================================================
def _require_money_role(s: Scope) -> None:
    if s.user.role not in MONEY_ROLES:
        raise Forbidden("Only students and investors taking part in the campaign hold wallets.")


def _validate_amount(amount: int) -> None:
    if amount <= 0:
        raise AppError(
            "The amount must be a whole number of virtual dollars above zero.",
            code="INVALID_AMOUNT",
            field="amount",
            status_code=422,
            details={"amount": amount},
        )


def _require_window(campaign: Campaign, allowed: tuple[str, ...], action: str) -> None:
    """Lifecycle check via access.require_status, re-coded as FUNDING_CLOSED (with the
    current status label) so the frontend can show its 'funding is closed' state."""
    try:
        require_status(campaign, allowed, action)
    except InvalidState as exc:
        message = closed_window_note(campaign) if action == "invest" else exc.message
        details = {**exc.details, "status_label": status_label(campaign)}
        raise InvalidState(message, code="FUNDING_CLOSED", details=details) from None


async def _require_wallet(s: Scope, campaign_id: uuid.UUID) -> Wallet:
    wallet = await my_wallet(s, campaign_id)
    if wallet is None:
        raise NotFound("You do not have a wallet in this campaign.", code="WALLET_NOT_FOUND")
    return wallet


async def _lock_wallet(s: Scope, wallet_id: uuid.UUID) -> None:
    """Serialise money movements on one wallet for the rest of this transaction (NFR2).

    Why not SELECT ... FOR UPDATE: PostgreSQL applies a table's UPDATE policies to row
    locks, and participants may not update wallets (RLS policy pf_staff_update), so their
    FOR UPDATE matches no row at all (verified against the real policies). A
    transaction-scoped advisory lock gives the same serialisation without widening their
    rights, and it is released automatically at commit or rollback. The ledger trigger
    still takes the real row lock as the final guard."""
    await s.session.execute(
        text("SELECT pg_advisory_xact_lock(:ns, hashtext(:key))"), {"ns": WALLET_LOCK_NS, "key": str(wallet_id)}
    )


async def _locked_state(s: Scope, wallet: Wallet) -> WalletState:
    """Lock the wallet, then read its balance (after the lock, so it cannot be stale)."""
    await _lock_wallet(s, wallet.id)
    state = await wallet_state(s.session, wallet.id)
    if state is None:  # pragma: no cover - the wallet row was just read
        raise NotFound("You do not have a wallet in this campaign.", code="WALLET_NOT_FOUND")
    if state.revoked:
        raise Forbidden(
            "Your wallet for this campaign has been withdrawn by the lecturer, so it cannot move money.",
            code="WALLET_REVOKED",
        )
    return state


async def _target_team(s: Scope, campaign: Campaign, team_id: uuid.UUID, viewer: Viewer) -> Team:
    """The team to back. Removed teams, teams of other campaigns and (for investors)
    low-visibility teams all look the same: not found (FR20 must not leak existence)."""
    team = await s.session.get(Team, team_id)
    if team is None or team.campaign_id != campaign.id or not team_listed_for(viewer, team):
        raise NotFound(
            "That team is not part of this campaign (it may have been removed).", code="TEAM_NOT_FOUND", field="team_id"
        )
    return team


def _check_balance(state: WalletState, amount: int) -> None:
    if amount > state.balance:
        raise Conflict(
            f"You only have {format_vd(state.balance)} left in your wallet, so you cannot invest {format_vd(amount)}.",
            code="INSUFFICIENT_BALANCE",
            field="amount",
            details={"balance": state.balance, "amount": amount},
        )


def _check_cap(campaign: Campaign, state: WalletState, team: Team, amount: int) -> None:
    cap = campaign.investment_cap
    already = state.holdings.get(team.id, 0)
    room = max(0, cap - already)
    if amount <= room:
        return
    if room == 0:
        message = f"You have already invested the maximum of {format_vd(cap)} in this team. Spread the rest across other teams."
    else:
        message = (
            f"The cap is {format_vd(cap)} per team. You already have {format_vd(already)} here, "
            f"so you can add at most {format_vd(room)}."
        )
    raise Conflict(message, code="CAP_EXCEEDED", field="amount", details={"cap": cap, "invested": already, "room_left": room})


async def _append(s: Scope, entry: LedgerEntry) -> None:
    """Insert one ledger row. A rule only the trigger caught (e.g. a race with the
    lecturer closing the window) still reaches the user as a friendly error."""
    s.session.add(entry)
    try:
        await s.session.flush()
    except DBAPIError as exc:
        translated = translate_db_error(exc)
        if translated is None:
            raise
        raise translated from exc
    await s.session.refresh(entry, ["created_at"])  # server default; avoid lazy IO later


# =============================================================================
# Live funding updates (pulse counters)
# =============================================================================
async def _announce_funding(s: Scope, campaign: Campaign, team_id: uuid.UUID, reason: str) -> None:
    """Move the campaign's funding counter in THIS transaction (core/events.py): browsers
    polling the pulse refetch their funding views once the investment has committed, and a
    rolled-back investment never moves the counter. No amount is published; every viewer
    then reads totals through campaign_team_totals(), which applies FR17 for them."""
    await events.publish(s.session, campaign.id, "funding", {"team_id": str(team_id), "reason": reason})


# =============================================================================
# Building responses
# =============================================================================
def _entry_out(
    entry: LedgerEntry, team: Team | None, campaign: Campaign, viewer: Viewer, *, reversed_: bool, can_withdraw: bool
) -> WalletEntry:
    return WalletEntry(
        id=entry.id,
        team_id=entry.team_id,
        display_name=team_display_name(viewer, campaign, team) if team else "Removed team",
        code=team.code if team else "",
        idea=team.idea if team else "",
        entry_type=entry.entry_type,
        amount=entry.amount,
        created_at=entry.created_at,
        reversal_of=entry.reversal_of,
        reversed=reversed_,
        can_withdraw=can_withdraw,
        note=entry.note,
        listed=team_listed_for(viewer, team) if team else False,
    )


async def _action_result(
    s: Scope, campaign: Campaign, team: Team, entry: LedgerEntry, viewer: Viewer, *, message: str, can_withdraw: bool
) -> LedgerActionResult:
    """Wallet and team figures AFTER the change, as the caller may see them. Totals come
    from campaign_team_totals() in the caller's own context, so they include the new row
    and stay null when the lecturer hides them (FR17)."""
    state = await wallet_state(s.session, entry.wallet_id)
    assert state is not None
    required = min_required(campaign, teams_available_to(viewer, await campaign_teams(s, campaign.id)))
    totals = await campaign_totals(s.session, campaign.id)
    team_totals = totals.teams.get(team.id)
    mine = state.holdings.get(team.id, 0)
    return LedgerActionResult(
        message=message,
        entry=_entry_out(entry, team, campaign, viewer, reversed_=False, can_withdraw=can_withdraw),
        wallet=summarise_wallet(state, required),
        team=TeamFundingSnapshot(
            team_id=team.id,
            display_name=team_display_name(viewer, campaign, team),
            total=team_totals.total if team_totals else None,
            backers=team_totals.backers if team_totals else None,
            totals_visible=totals.visible,
            my_investment=mine,
            cap_left=max(0, campaign.investment_cap - mine),
        ),
    )


# =============================================================================
# Commands
# =============================================================================
async def invest(s: Scope, campaign_id: uuid.UUID, team_id: uuid.UUID, amount: int) -> LedgerActionResult:
    """Move `amount` virtual dollars from the caller's wallet into `team_id` (FR14).

    Pre-checks in order: access, funding window, amount, team, self-investment, wallet,
    then - under the wallet lock - revocation, balance and cap. The trigger re-checks all
    of them on insert, so a race can only ever end in a refusal, never an overdraft."""
    campaign = await require_campaign_viewer(s, campaign_id)
    _require_money_role(s)
    _require_window(campaign, INVEST_STATES, "invest")
    _validate_amount(amount)
    viewer = viewer_from_scope(s)
    team = await _target_team(s, campaign, team_id, viewer)
    if viewer.owns(team.id):
        raise Conflict(
            "You cannot invest in your own team. Back the other teams whose pitches convince you.",
            code="SELF_INVESTMENT",
            field="team_id",
        )
    wallet = await _require_wallet(s, campaign_id)
    state = await _locked_state(s, wallet)
    _check_balance(state, amount)
    _check_cap(campaign, state, team, amount)

    entry = LedgerEntry(
        wallet_id=wallet.id,
        team_id=team.id,
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        amount=amount,
        entry_type=EntryType.INVEST.value,
        actor_user_id=s.user.id,
    )
    await _append(s, entry)
    name = team_display_name(viewer, campaign, team)
    result = await _action_result(
        s, campaign, team, entry, viewer, message=f"You invested {format_vd(amount)} in {name}.", can_withdraw=True
    )
    # Audit last: it takes the tenant's hash-chain lock, which should be the final lock taken (FR31).
    await audit.record(
        s.session,
        s.ctx,
        "ledger.invest",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="ledger_entry",
        entity_id=entry.id,
        payload={
            "team_id": str(team.id),
            "team_code": team.code,
            "amount": amount,
            "wallet_id": str(wallet.id),
            "wallet_kind": state.kind,
            "balance_after": result.wallet.balance,
        },
        ip=s.ip,
    )
    await _announce_funding(s, campaign, team.id, "invest")
    return result


async def _own_entry(s: Scope, entry_id: uuid.UUID) -> tuple[LedgerEntry, Wallet]:
    """One of the caller's own ledger rows. RLS already hides other people's rows from
    participants (FR18); the explicit owner check is a second layer."""
    entry = await s.session.get(LedgerEntry, entry_id)
    wallet = await s.session.get(Wallet, entry.wallet_id) if entry else None
    if entry is None or wallet is None or wallet.user_id != s.user.id:
        raise NotFound("That investment does not exist or is not yours.", code="ENTRY_NOT_FOUND")
    return entry, wallet


async def _is_reversed(s: Scope, entry_id: uuid.UUID) -> bool:
    found = await s.session.execute(select(LedgerEntry.id).where(LedgerEntry.reversal_of == entry_id).limit(1))
    return found.first() is not None


async def withdraw(s: Scope, entry_id: uuid.UUID) -> LedgerActionResult:
    """Withdraw one of the caller's investments by appending a mirrored REVERSAL row.
    Nothing is edited or deleted: the audit trail keeps what the investor did (IR 3.6.3)."""
    _require_money_role(s)
    original, wallet = await _own_entry(s, entry_id)
    campaign = await require_campaign_viewer(s, original.campaign_id)
    if original.entry_type != EntryType.INVEST:
        raise Conflict("Only an investment can be withdrawn; this row is already a withdrawal.", code="NOT_AN_INVESTMENT")
    _require_window(campaign, WITHDRAW_STATES, "withdraw an investment")
    await _locked_state(s, wallet)
    if await _is_reversed(s, original.id):
        raise Conflict("That investment has already been withdrawn.", code="ALREADY_WITHDRAWN")

    reversal = LedgerEntry(
        wallet_id=wallet.id,
        team_id=original.team_id,
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        amount=original.amount,
        entry_type=EntryType.REVERSAL.value,
        reversal_of=original.id,
        actor_user_id=s.user.id,
    )
    try:
        await _append(s, reversal)
    except AppError as exc:  # unique(reversal_of): a parallel withdrawal won the race
        if exc.code == "DUPLICATE":
            raise Conflict("That investment has already been withdrawn.", code="ALREADY_WITHDRAWN") from exc
        raise
    team = await s.session.get(Team, original.team_id)
    assert team is not None
    viewer = viewer_from_scope(s)
    name = team_display_name(viewer, campaign, team)
    result = await _action_result(
        s,
        campaign,
        team,
        reversal,
        viewer,
        message=f"You withdrew {format_vd(original.amount)} from {name}. It is back in your wallet.",
        can_withdraw=False,
    )
    await audit.record(
        s.session,
        s.ctx,
        "ledger.withdraw",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="ledger_entry",
        entity_id=reversal.id,
        payload={
            "reversal_of": str(original.id),
            "team_id": str(team.id),
            "team_code": team.code,
            "amount": original.amount,
            "wallet_id": str(wallet.id),
            "balance_after": result.wallet.balance,
        },
        ip=s.ip,
    )
    await _announce_funding(s, campaign, team.id, "withdraw")
    return result


# =============================================================================
# Queries
# =============================================================================
def _holding(team: Team, amount: int, campaign: Campaign, viewer: Viewer) -> WalletHolding:
    cap_left = max(0, campaign.investment_cap - amount)
    return WalletHolding(
        team_id=team.id,
        display_name=team_display_name(viewer, campaign, team),
        code=team.code,
        idea=team.idea,
        color_index=team.color_index,
        amount=amount,
        cap_left=cap_left,
        at_cap=cap_left == 0,
        listed=team_listed_for(viewer, team),
    )


async def my_wallet_view(s: Scope, campaign_id: uuid.UUID) -> MyWallet:
    """The participant's wallet page: balance, holdings with cap room, history (FR13-FR15)."""
    campaign = await require_campaign_viewer(s, campaign_id)
    _require_money_role(s)
    wallet = await _require_wallet(s, campaign_id)
    state = await wallet_state(s.session, wallet.id)
    assert state is not None
    viewer = viewer_from_scope(s)
    teams = {team.id: team for team in await campaign_teams(s, campaign_id, include_removed=True)}
    required = min_required(campaign, teams_available_to(viewer, teams.values()))

    rows = (
        await s.session.execute(
            select(LedgerEntry)
            .where(LedgerEntry.wallet_id == wallet.id)
            .order_by(LedgerEntry.created_at.desc(), LedgerEntry.id.desc())
        )
    ).scalars().all()
    reversed_ids = {row.reversal_of for row in rows if row.reversal_of is not None}
    window_open = campaign.status in WITHDRAW_STATES and not state.revoked
    entries = [
        _entry_out(
            row,
            teams.get(row.team_id),
            campaign,
            viewer,
            reversed_=row.id in reversed_ids,
            can_withdraw=window_open and row.entry_type == EntryType.INVEST and row.id not in reversed_ids,
        )
        for row in rows
    ]
    holdings = sorted(
        (_holding(teams[team_id], amount, campaign, viewer) for team_id, amount in state.holdings.items() if team_id in teams),
        key=lambda h: (-h.amount, h.display_name.casefold()),
    )
    note = investing_note(campaign, state, s.user.role)
    return MyWallet(
        wallet_id=wallet.id,
        campaign_id=campaign.id,
        campaign_status=campaign.status,
        kind=state.kind,
        opening=state.opening_balance,
        invested=state.invested,
        balance=state.balance,
        cap=campaign.investment_cap,
        distinct_teams=state.distinct_teams,
        min_required=required,
        complete=state.complete(required),
        remaining_to_complete=max(0, required - state.distinct_teams),
        teams_at_cap=sum(1 for h in holdings if h.at_cap),
        revoked=state.revoked,
        can_invest=note is None,
        invest_note=note,
        holdings=holdings,
        entries=entries,
    )


_WALLETS_SQL = text(
    """
    WITH net AS (
        SELECT e.wallet_id, e.team_id,
               SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END) AS amount,
               MAX(e.created_at) AS last_at
          FROM ledger_entries e WHERE e.campaign_id = :c
         GROUP BY e.wallet_id, e.team_id
    ), per_wallet AS (
        SELECT wallet_id, SUM(amount) AS invested,
               COUNT(*) FILTER (WHERE amount > 0) AS distinct_teams, MAX(last_at) AS last_at
          FROM net GROUP BY wallet_id
    )
    SELECT w.id AS wallet_id, w.user_id, u.full_name, u.email, w.kind, w.opening_balance, w.revoked_at,
           COALESCE(p.invested, 0) AS invested, COALESCE(p.distinct_teams, 0) AS distinct_teams, p.last_at
      FROM wallets w
      JOIN users u ON u.id = w.user_id
      LEFT JOIN per_wallet p ON p.wallet_id = w.id
     WHERE w.campaign_id = :c
     ORDER BY CASE w.kind WHEN 'student' THEN 0 ELSE 1 END, lower(u.full_name)
    """
)


async def student_teams(s: Scope, campaign_id: uuid.UUID) -> dict[uuid.UUID, Team]:
    """user_id -> active team, for the students of the campaign."""
    rows = await s.session.execute(
        select(TeamMember.user_id, Team)
        .join(Team, Team.id == TeamMember.team_id)
        .where(TeamMember.campaign_id == campaign_id, TeamMember.removed_at.is_(None), Team.removed_at.is_(None))
    )
    return {user_id: team for user_id, team in rows.all()}


async def _owned_campaign(s: Scope, campaign_id: uuid.UUID) -> Campaign:
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    return campaign


async def campaign_wallets(s: Scope, campaign_id: uuid.UUID) -> CampaignWallets:
    """Every wallet with owner, balance, spread and FR15 completeness (lecturer only)."""
    campaign = await _owned_campaign(s, campaign_id)
    teams = await campaign_teams(s, campaign_id)
    listed_for_investors = sum(1 for team in teams if not team.low_visibility)
    team_of = await student_teams(s, campaign_id)

    wallets: list[CampaignWalletRow] = []
    for row in (await s.session.execute(_WALLETS_SQL, {"c": campaign_id})).all():
        team = team_of.get(row.user_id) if row.kind == "student" else None
        if row.kind == "student":
            available = len(teams) - (1 if team else 0)
        else:
            available = listed_for_investors
        required = min_required(campaign, available)
        invested = int(row.invested)
        wallets.append(
            CampaignWalletRow(
                wallet_id=row.wallet_id,
                user_id=row.user_id,
                owner_name=row.full_name,
                email=row.email,
                kind=row.kind,
                team_id=team.id if team else None,
                team_name=team.name if team else None,
                opening=int(row.opening_balance),
                invested=invested,
                balance=int(row.opening_balance) - invested,
                distinct_teams=int(row.distinct_teams),
                min_required=required,
                complete=int(row.distinct_teams) >= required,
                revoked=row.revoked_at is not None,
                last_activity_at=row.last_at,
            )
        )
    active = [w for w in wallets if not w.revoked]
    complete = sum(1 for w in active if w.complete)
    return CampaignWallets(
        campaign_id=campaign.id,
        min_distinct_allocations=campaign.min_distinct_allocations,
        exclude_incomplete_wallets=campaign.exclude_incomplete_wallets,
        totals=CampaignWalletTotals(
            wallets=len(wallets),
            active=len(active),
            complete=complete,
            completion_rate=round(complete / len(active), 4) if active else 0.0,
            opening_total=sum(w.opening for w in wallets),
            invested_total=sum(w.invested for w in wallets),
            balance_total=sum(w.balance for w in wallets),
        ),
        wallets=wallets,
    )


def _ledger_conditions(
    campaign_id: uuid.UUID, team_id: uuid.UUID | None, user_id: uuid.UUID | None, entry_type: str | None
) -> list[Any]:
    conditions: list[Any] = [LedgerEntry.campaign_id == campaign_id]
    if team_id is not None:
        conditions.append(LedgerEntry.team_id == team_id)
    if user_id is not None:
        conditions.append(Wallet.user_id == user_id)
    if entry_type is not None:
        conditions.append(LedgerEntry.entry_type == entry_type)
    return conditions


async def _ledger_rows(s: Scope, conditions: list[Any], *, limit: int | None, offset: int) -> list[LedgerRow]:
    """Ledger rows with team, owner and actor names, newest first."""
    owner = aliased(User)
    actor = aliased(User)
    stmt = (
        select(LedgerEntry, Team.name, Team.code, owner.id, owner.full_name, Wallet.kind, actor.full_name)
        .join(Wallet, Wallet.id == LedgerEntry.wallet_id)
        .join(owner, owner.id == Wallet.user_id)
        .join(Team, Team.id == LedgerEntry.team_id)
        .outerjoin(actor, actor.id == LedgerEntry.actor_user_id)
        .where(*conditions)
        .order_by(LedgerEntry.created_at.desc(), LedgerEntry.id.desc())
        .offset(offset)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await s.session.execute(stmt)).all()
    ids = [row[0].id for row in rows]
    reversed_ids: set[uuid.UUID] = set()
    if ids:
        found = await s.session.execute(select(LedgerEntry.reversal_of).where(LedgerEntry.reversal_of.in_(ids)))
        reversed_ids = {value for value in found.scalars() if value is not None}
    return [
        LedgerRow(
            id=entry.id,
            created_at=entry.created_at,
            entry_type=entry.entry_type,
            amount=entry.amount,
            team_id=entry.team_id,
            team_name=team_name,
            team_code=team_code,
            wallet_id=entry.wallet_id,
            investor_id=owner_id,
            investor_name=owner_name,
            investor_kind=kind,
            reversal_of=entry.reversal_of,
            reversed=entry.id in reversed_ids,
            actor_user_id=entry.actor_user_id,
            actor_name=actor_name,
            note=entry.note,
        )
        for entry, team_name, team_code, owner_id, owner_name, kind, actor_name in rows
    ]


async def ledger_page(
    s: Scope,
    campaign_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
    team_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    entry_type: str | None = None,
) -> LedgerPage:
    """Every ledger entry of the campaign, newest first, with names (lecturer only)."""
    await _owned_campaign(s, campaign_id)
    conditions = _ledger_conditions(campaign_id, team_id, user_id, entry_type)
    total = await s.session.scalar(
        select(func.count(LedgerEntry.id)).join(Wallet, Wallet.id == LedgerEntry.wallet_id).where(*conditions)
    )
    items = await _ledger_rows(s, conditions, limit=limit, offset=offset)
    total = int(total or 0)
    return LedgerPage(items=items, total=total, limit=limit, offset=offset, has_more=offset + len(items) < total)


async def ledger_export(s: Scope, campaign_id: uuid.UUID) -> tuple[Campaign, list[LedgerRow]]:
    """The whole ledger of the campaign for the CSV export (lecturer only)."""
    campaign = await _owned_campaign(s, campaign_id)
    rows = await _ledger_rows(s, _ledger_conditions(campaign_id, None, None, None), limit=None, offset=0)
    return campaign, rows


def _export_filename(campaign: Campaign) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", campaign.title.lower()).strip("-")[:40] or "campaign"
    return f"pitchfund-ledger-{slug}-{datetime.now(UTC):%Y%m%d}.csv"


def _csv_text(rows: list[LedgerRow]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "created_at", "entry_type", "amount", "team_code", "team_name", "wallet_owner", "owner_kind",
         "reversal_of", "reversed", "written_by", "note"]
    )
    for row in reversed(rows):  # oldest first reads like an account statement
        writer.writerow(
            [
                row.id,
                row.created_at.isoformat(),
                row.entry_type,
                row.amount,
                csv_safe(row.team_code),
                csv_safe(row.team_name),
                csv_safe(row.investor_name),
                row.investor_kind,
                row.reversal_of or "",
                "yes" if row.reversed else "no",
                csv_safe(row.actor_name or ""),
                csv_safe(row.note or ""),
            ]
        )
    return "﻿" + buffer.getvalue()  # BOM: Excel then reads names with accents correctly


async def ledger_csv(s: Scope, campaign_id: uuid.UUID) -> tuple[str, str]:
    """(file name, CSV text) of the complete append-only ledger, oldest first - e.g. as
    evidence attached to the marking record (lecturer only)."""
    campaign, rows = await ledger_export(s, campaign_id)
    return _export_filename(campaign), _csv_text(rows)
