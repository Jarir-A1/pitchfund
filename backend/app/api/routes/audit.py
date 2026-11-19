"""/api/campaigns/{id}/audit: the campaign's audit trail, chain check and CSV export (module B).

The audit log is append-only and hash-chained per lecturer (FR31, NFR12; core/audit.py).
Only the owning lecturer reads it: row-level security returns no audit rows to students or
investors, because entries can reveal who invested in whom (FR18).
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import AfterValidator
from sqlalchemy import func, select

from app.api.deps import Scope, scoped
from app.core import audit
from app.db.models import AuditLog, Campaign, User
from app.schemas.audit import AuditEntryOut, AuditPage, AuditVerifyOut
from app.services.access import STATUS_LABEL, load_campaign, require_lecturer

router = APIRouter(tags=["audit"])

# scope="function": the transaction ends before the response is sent (see routes/campaigns.py).
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]
_ACTION_CHARS = re.compile(r"^[A-Za-z0-9_.]*$")


def _action_prefix(value: str | None) -> str | None:
    """Action names are dotted words (core/audit.py), so anything else cannot match. Checking
    here also keeps characters PostgreSQL rejects (e.g. NUL) from turning into a 500."""
    if value is not None and not _ACTION_CHARS.match(value):
        raise ValueError("Filter by an action name such as 'team.' or 'ledger.invest' (letters, digits, '_' and '.').")
    return value


ActionFilter = Annotated[
    str | None,
    Query(max_length=80, description="Only actions starting with this text, e.g. 'team.' or 'campaign.transition'."),
    AfterValidator(_action_prefix),
]
MAX_PAGE = 200
PG_BIGINT_MAX = 2**63 - 1  # audit_log.id is BIGINT; a larger before_id cannot even be sent to PostgreSQL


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


# --------------------------------------------------------------------------- endpoints
@router.get("/campaigns/{campaign_id}/audit", response_model=AuditPage, summary="Audit trail of a campaign (newest first)")
async def list_audit(
    campaign_id: uuid.UUID,
    s: LecturerScope,
    action: ActionFilter = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE, description="Entries per page (at most 200).")] = 50,
    before_id: Annotated[int | None, Query(ge=1, le=PG_BIGINT_MAX, description="Return entries older than this id.")] = None,
) -> AuditPage:
    campaign = await _owned_campaign(s, campaign_id)
    rows = await _entries(s, campaign, action=action, before_id=before_id, limit=limit + 1)
    has_more = len(rows) > limit
    rows = rows[:limit]
    return AuditPage(
        entries=[_entry_out(entry, name) for entry, name in rows],
        has_more=has_more,
        next_before_id=rows[-1][0].id if has_more and rows else None,
    )


@router.get(
    "/campaigns/{campaign_id}/audit/verify", response_model=AuditVerifyOut, summary="Check the audit hash chain"
)
async def verify_audit(campaign_id: uuid.UUID, s: LecturerScope) -> AuditVerifyOut:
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


@router.get(
    "/campaigns/{campaign_id}/audit/export.csv",
    response_class=Response,
    summary="Download the audit trail as CSV",
    responses={200: {"content": {"text/csv": {}}, "description": "The campaign's audit entries, oldest first."}},
)
async def export_audit(campaign_id: uuid.UUID, s: LecturerScope, action: ActionFilter = None) -> Response:
    campaign = await _owned_campaign(s, campaign_id)
    rows = await _entries(s, campaign, action=action, newest_first=False)
    return Response(
        content=_csv_text(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_filename(campaign)}"'},
    )
