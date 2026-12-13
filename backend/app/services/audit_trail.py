"""The campaign audit trail as the lecturer reads it: one plain-English sentence per entry,
paging, the hash-chain check and the CSV export (FR31, NFR12).

The audit log is append-only and hash-chained per lecturer (core/audit.py). Only the owning
lecturer reads it: row-level security returns no audit rows to students or investors,
because entries can reveal who invested in whom (FR18).
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from app.core import audit
from app.core.context import Scope
from app.db.models import AuditLog, Campaign, User
from app.schemas.audit import AuditEntryOut, AuditPage, AuditVerifyOut
from app.services.access import STATUS_LABEL, load_campaign, require_lecturer

ACTION_CHARS = re.compile(r"^[A-Za-z0-9_.]*$")


def action_prefix(value: str | None) -> str | None:
    """Action names are dotted words (core/audit.py), so anything else cannot match. Checking
    here also keeps characters PostgreSQL rejects (e.g. NUL) from turning into a 500."""
    if value is not None and not ACTION_CHARS.match(value):
        raise ValueError("Filter by an action name such as 'team.' or 'ledger.invest' (letters, digits, '_' and '.').")
    return value


# --------------------------------------------------------------------------- plain-English summaries
def _money(value: Any) -> str:
    try:
        return f"V${int(value):,}"
    except (TypeError, ValueError):
        return "V$?"


def _label(status: Any) -> str:
    return STATUS_LABEL.get(str(status), str(status))


def _with_reason(sentence: str, payload: dict[str, Any]) -> str:
    return f"{sentence}. Reason: {payload['reason']}" if payload.get("reason") else sentence


def _settings(p: dict[str, Any]) -> str:
    fields = sorted((p.get("changes") or {}).keys())
    noun = "setting" if len(fields) == 1 else "settings"
    return _with_reason(f"Changed {len(fields)} {noun}: {', '.join(fields)}", p)


def _members(p: dict[str, Any]) -> str:
    n = len(p.get("members") or [])
    return f"{n} member{'' if n == 1 else 's'}"


_SUMMARIES: dict[str, Callable[[dict[str, Any]], str]] = {
    "campaign.created": lambda p: f"Created the campaign \"{p.get('title', '')}\"",
    "campaign.settings_changed": _settings,
    "campaign.transition": lambda p: _with_reason(f"Moved the campaign from {_label(p.get('from'))} to {_label(p.get('to'))}", p),
    "campaign.cloned": lambda p: f"Created this campaign as a copy of \"{p.get('from_title', '')}\"",
    "team.formed": lambda p: f"Formed team {p.get('team')} ({p.get('code')}) with {_members(p)}",
    "team.removed": lambda p: (
        f"Removed team {p.get('team')} and refunded {p.get('refunded_investments', 0)} investment(s) "
        f"worth {_money(p.get('refunded_amount', 0))}"
    ),
    "team.renamed": lambda p: f"Renamed team {p.get('old_name')} to {p.get('team')}",
    "team.member_added": lambda p: f"Added {p.get('email')} to team {p.get('team')}",
    "team.member_removed": lambda p: f"Removed a member from team {p.get('team')}",
    "team.join_code_regenerated": lambda p: f"Replaced the join code of team {p.get('team')}",
    "team.pitch_updated": lambda p: f"Updated the pitch card of team {p.get('team')} ({', '.join(p.get('fields') or [])})",
    "team.low_visibility_changed": lambda p: _with_reason(
        f"Turned low visibility {'on' if p.get('enabled') else 'off'} for team {p.get('team')}", p
    ),
    "investor.invited": lambda p: f"Invited investor {p.get('email')} with {_money(p.get('opening_balance'))}",
    "investor.reinstated": lambda p: f"Re-invited investor {p.get('email')}",
    "investor.removed": lambda p: f"Removed investor {p.get('email')}; their {_money(p.get('invested'))} of investments stay",
    # Actions written by other modules. Their payloads are read defensively (.get with a
    # fallback) so a payload change elsewhere can never break this timeline.
    "team.member_joined": lambda p: "A student joined a team with its join code",
    "notice.acknowledged": lambda p: f"A participant acknowledged the data notice (version {p.get('settings_version', '?')})",
    "ledger.invest": lambda p: f"Invested {_money(p.get('amount'))} in team {p.get('team_code') or '?'}",
    "ledger.withdraw": lambda p: f"Withdrew {_money(p.get('amount'))} from team {p.get('team_code') or '?'}",
    "rubric.uploaded": lambda p: "Uploaded a marking rubric",
    "rubric.confirmed": lambda p: "Confirmed the rubric criteria",
    "brief.uploaded": lambda p: "Uploaded the assignment brief",
    "submission.uploaded": lambda p: "A team uploaded a new submission version",
    "submission.cleared": lambda p: "A team removed part of its submission",
    "judge.run_started": lambda p: "Started an AI Judge run",
    "judge.run_completed": lambda p: "An AI Judge run finished",
    "judge.score_escalated": lambda p: "A score was escalated for manual marking",
    "judge.run_cancelled": lambda p: "Cancelled an AI Judge run",
    "judge.run_retried": lambda p: "Retried an AI Judge run",
    "evaluation.study_started": lambda p: (
        f"Started the {p.get('preset', 'standard')} evaluation ({p.get('runs', '?')} judging runs)"
        if p.get("preset") else "Started an evaluation study"
    ),
    "evaluation.study_stopped": lambda p: (
        f"Stopped the evaluation: {p.get('cancelled_runs', 0)} unfinished run(s) cancelled, "
        f"{p.get('kept_runs', 0)} finished run(s) kept"
    ),
    "evaluation.marks_saved": lambda p: "Saved blind marks for the agreement check",
    # Events of evaluation features removed in December 2026: the hash-chained log keeps them.
    "evaluation.runs_added": lambda p: f"Added {p.get('runs', 1)} run(s) to the latest evaluation",
    "evaluation.citation_audited": lambda p: "Audited a citation of the AI Judge",
    "campaign.deleted": lambda p: (
        f"Deleted the campaign \"{p.get('title', '')}\" with all its data"
        if p.get("reason") != "retention_period_ended"
        else f"Deleted the campaign \"{p.get('title', '')}\" when its retention period ended"
    ),
    "score.overridden": lambda p: _with_reason("Overrode a criterion score", p),
    "award.changed": lambda p: "Changed a proposed award",
    "award.published": lambda p: "Published the awards",
    "award.revised": lambda p: _with_reason("Reopened the published results for revision", p),
}


def describe(action: str, payload: dict[str, Any]) -> str:
    """One readable sentence per entry. Unknown actions (other modules) get a generic text,
    and a malformed payload never breaks the listing."""
    formatter = _SUMMARIES.get(action)
    if formatter is not None:
        try:
            return formatter(payload or {})
        except Exception:  # noqa: BLE001 - a summary is cosmetic; fall back below
            pass
    entity, _, verb = action.partition(".")
    return f"{entity.capitalize()}: {verb.replace('_', ' ')}" if verb else action


# --------------------------------------------------------------------------- queries
async def _owned_campaign(s: Scope, campaign_id: uuid.UUID) -> Campaign:
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    return campaign


async def _entries(
    s: Scope,
    campaign: Campaign,
    *,
    action: str | None,
    before_id: int | None = None,
    limit: int | None = None,
    newest_first: bool = True,
) -> list[tuple[AuditLog, str | None]]:
    stmt = (
        select(AuditLog, User.full_name)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.owner_lecturer_id == campaign.owner_lecturer_id, AuditLog.campaign_id == campaign.id)
    )
    if action:
        stmt = stmt.where(AuditLog.action.startswith(action, autoescape=True))
    if before_id is not None:
        stmt = stmt.where(AuditLog.id < before_id)
    stmt = stmt.order_by(AuditLog.id.desc() if newest_first else AuditLog.id.asc())
    if limit is not None:
        stmt = stmt.limit(limit)
    return [(row[0], row[1]) for row in (await s.session.execute(stmt)).all()]


def _entry_out(entry: AuditLog, actor_name: str | None) -> AuditEntryOut:
    return AuditEntryOut(
        id=entry.id,
        created_at=entry.created_at,
        action=entry.action,
        summary=describe(entry.action, entry.payload),
        actor_user_id=entry.actor_user_id,
        actor_name=actor_name,
        actor_role=entry.actor_role,
        entity_type=entry.entity_type,
        entity_id=entry.entity_id,
        payload=entry.payload,
        prev_hash=entry.prev_hash,
        hash=entry.hash,
    )


# --------------------------------------------------------------------------- CSV
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: object) -> str:
    """Spreadsheet programs run cells that start with = + - @ as formulas. Team names and
    payloads come from users, so such cells get a leading apostrophe (OWASP CSV injection)."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def _filename(campaign: Campaign) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", campaign.title.lower()).strip("-")[:40] or "campaign"
    return f"pitchfund-audit-{slug}-{datetime.now(UTC):%Y%m%d}.csv"


def _csv_text(rows: list[tuple[AuditLog, str | None]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "created_at", "actor", "actor_role", "action", "summary", "entity_type", "entity_id", "payload", "prev_hash", "hash"]
    )
    for entry, actor_name in rows:
        writer.writerow(
            [
                entry.id,
                entry.created_at.isoformat(),
                csv_safe(actor_name or ""),
                entry.actor_role or "",
                csv_safe(entry.action),
                csv_safe(describe(entry.action, entry.payload)),
                entry.entity_type or "",
                entry.entity_id or "",
                csv_safe(_json(entry.payload)),
                entry.prev_hash,
                entry.hash,
            ]
        )
    return "\ufeff" + buffer.getvalue()  # BOM: Excel then reads names with accents correctly


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


# --------------------------------------------------------------------------- the three views
async def audit_page(s: Scope, campaign_id: uuid.UUID, *, action: str | None, limit: int, before_id: int | None) -> AuditPage:
    campaign = await _owned_campaign(s, campaign_id)
    rows = await _entries(s, campaign, action=action, before_id=before_id, limit=limit + 1)
    has_more = len(rows) > limit
    rows = rows[:limit]
    return AuditPage(
        entries=[_entry_out(entry, name) for entry, name in rows],
        has_more=has_more,
        next_before_id=rows[-1][0].id if has_more and rows else None,
    )


async def verify(s: Scope, campaign_id: uuid.UUID) -> AuditVerifyOut:
    """Recomputes sha256(prev_hash || row) for every entry of the lecturer's chain (FR31)."""
    campaign = await _owned_campaign(s, campaign_id)
    result = await audit.verify_chain(s.session, campaign.owner_lecturer_id)
    campaign_entries = (
        await s.session.execute(select(func.count()).select_from(AuditLog).where(AuditLog.campaign_id == campaign.id))
    ).scalar_one()
    if result["intact"]:
        message = f"All {result['checked']} entries in your audit chain are intact."
    else:
        message = (
            f"The audit chain is broken at entry #{result['first_broken_id']}: an entry was changed or "
            "removed outside PitchFund."
        )
    return AuditVerifyOut(
        intact=result["intact"],
        checked=result["checked"],
        first_broken_id=result["first_broken_id"],
        campaign_entries=int(campaign_entries),
        checked_at=datetime.now(UTC),
        message=message,
    )


async def export_csv(s: Scope, campaign_id: uuid.UUID, *, action: str | None) -> tuple[str, str]:
    """(file name, CSV text) of the campaign's audit entries, oldest first."""
    campaign = await _owned_campaign(s, campaign_id)
    rows = await _entries(s, campaign, action=action, newest_first=False)
    return _filename(campaign), _csv_text(rows)
