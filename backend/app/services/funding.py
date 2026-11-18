"""Read-side helpers for the virtual-dollar ledger.

Balances are DERIVED from ledger rows, never stored (IR 3.6.3). Funding totals for
participants come from the SECURITY DEFINER function campaign_team_totals(), which
already applies the lecturer's visibility setting (FR17) - so totals are None when the
viewer may not see them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class TeamTotals:
    team_id: uuid.UUID
    total: int | None        # None when hidden from this viewer
    backers: int | None
    visible: bool


@dataclass(frozen=True)
class CampaignTotals:
    teams: dict[uuid.UUID, TeamTotals]
    investments: int | None   # live (not reversed) investments in the campaign, if visible
    visible: bool

    def total_for(self, team_id: uuid.UUID) -> int | None:
        t = self.teams.get(team_id)
        return t.total if t else None

    @property
    def campaign_total(self) -> int | None:
        if not self.visible:
            return None
        return sum((t.total or 0) for t in self.teams.values())


async def campaign_totals(session: AsyncSession, campaign_id: uuid.UUID) -> CampaignTotals:
    rows = (await session.execute(text("SELECT * FROM campaign_team_totals(:c)"), {"c": campaign_id})).all()
    teams = {
        r.team_id: TeamTotals(
            team_id=r.team_id,
            total=int(r.total) if r.total is not None else None,
            backers=int(r.backers) if r.backers is not None else None,
            visible=bool(r.totals_visible),
        )
        for r in rows
    }
    visible = bool(rows[0].totals_visible) if rows else True
    investments = int(rows[0].investments) if rows and rows[0].investments is not None else (0 if visible else None)
    return CampaignTotals(teams=teams, investments=investments, visible=visible)


@dataclass
class WalletState:
    wallet_id: uuid.UUID
    campaign_id: uuid.UUID
    user_id: uuid.UUID
    kind: str
    opening_balance: int
    invested: int
    balance: int
    holdings: dict[uuid.UUID, int] = field(default_factory=dict)  # team_id -> net amount (> 0 only)
    revoked: bool = False

    @property
    def distinct_teams(self) -> int:
        return len(self.holdings)

    def complete(self, min_distinct: int) -> bool:
        """FR15: a wallet counts as complete after enough distinct allocations."""
        return self.distinct_teams >= min_distinct


async def wallet_state(session: AsyncSession, wallet_id: uuid.UUID) -> WalletState | None:
    row = (
        await session.execute(
            text(
                "SELECT w.id, w.campaign_id, w.user_id, w.kind, w.opening_balance, w.revoked_at, "
                "b.invested, b.balance FROM wallets w JOIN wallet_balances b ON b.wallet_id = w.id WHERE w.id = :w"
            ),
            {"w": wallet_id},
        )
    ).first()
    if row is None:
        return None
    holdings_rows = (
        await session.execute(
            text(
                "SELECT team_id, SUM(CASE WHEN entry_type = 'INVEST' THEN amount ELSE -amount END) AS net "
                "FROM ledger_entries WHERE wallet_id = :w GROUP BY team_id"
            ),
            {"w": wallet_id},
        )
    ).all()
    return WalletState(
        wallet_id=row.id,
        campaign_id=row.campaign_id,
        user_id=row.user_id,
        kind=row.kind,
        opening_balance=int(row.opening_balance),
        invested=int(row.invested),
        balance=int(row.balance),
        holdings={h.team_id: int(h.net) for h in holdings_rows if int(h.net) > 0},
        revoked=row.revoked_at is not None,
    )


async def funding_signal(
    session: AsyncSession, campaign_id: uuid.UUID, *, min_distinct: int, exclude_incomplete: bool
) -> dict[uuid.UUID, int]:
    """Funding per team used for SCORING (staff context only).

    With exclude_incomplete (FR15), money from wallets that backed fewer than
    `min_distinct` teams does not count towards the funding signal."""
    rows = (
        await session.execute(
            text(
                """
                WITH net AS (
                    SELECT e.wallet_id, e.team_id,
                           SUM(CASE WHEN e.entry_type = 'INVEST' THEN e.amount ELSE -e.amount END) AS amount
                      FROM ledger_entries e WHERE e.campaign_id = :c GROUP BY e.wallet_id, e.team_id
                ), spread AS (
                    SELECT wallet_id, COUNT(*) FILTER (WHERE amount > 0) AS distinct_teams FROM net GROUP BY wallet_id
                )
                SELECT t.id AS team_id,
                       COALESCE(SUM(n.amount) FILTER (
                           WHERE n.amount > 0 AND (NOT :excl OR s.distinct_teams >= :min)), 0) AS total
                  FROM teams t
                  LEFT JOIN net n ON n.team_id = t.id
                  LEFT JOIN spread s ON s.wallet_id = n.wallet_id
                 WHERE t.campaign_id = :c AND t.removed_at IS NULL
                 GROUP BY t.id
                """
            ),
            {"c": campaign_id, "excl": exclude_incomplete, "min": min_distinct},
        )
    ).all()
    return {r.team_id: int(r.total) for r in rows}
