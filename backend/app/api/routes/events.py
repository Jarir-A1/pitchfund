"""/api/campaigns/{id}/events: live campaign updates as Server-Sent Events (module D).

Producers publish with app.core.events.publish() inside their transaction; PostgreSQL
NOTIFY delivers the event only if that transaction commits, and the broker fans it out to
every subscriber of the campaign (core/events.py). This route decides, PER VIEWER, what
each subscriber may receive:

    funding         lecturer: everything. Participants: figures only while totals are
                    visible to them (FR17, the same rule as campaign_team_totals()); while
                    hidden, nothing per team is sent - counting events per team would
                    otherwise reveal who is being backed. Investors never hear about
                    low-visibility teams (FR20) and never receive the campaign total
                    (it would let them subtract their way to a hidden team's total).
    lifecycle,      everyone; they also trigger a re-check of the viewer's access and
    settings        visibility, since a new status or setting can change both.
    submission      lecturer and the members of that team only (private room, FR6).
    results         everyone, reduced to non-score keys (investors never get scores).
    judge_progress  lecturer only; unknown event types: lecturer only (fail closed).

No database transaction is held while streaming: access is checked in a short session
before the stream starts and re-checked at least every REFRESH_SECONDS, so a removed
investor or a signed-out user stops receiving events (NFR1, FR20). A comment ping every
PING_SECONDS keeps proxies from closing an idle connection.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette import EventSourceResponse, ServerSentEvent

from app.api.deps import CurrentUser, Scope, require_roles
from app.core.errors import AppError, NotAuthenticated
from app.core.events import broker
from app.db.enums import BackerVisibility
from app.db.models import AuthSession, Campaign, Team, User
from app.db.session import user_session
from app.schemas.pitches import LiveFunding, LiveHello
from app.services.funding import campaign_totals
from app.services.ledger import require_campaign_viewer
from app.services.pitches import lecturer_participants_see, participant_totals_visible, viewer_sees_totals
from app.services.visibility import funding_note, leaderboard_allowed, viewer_from_scope

log = logging.getLogger("pitchfund.sse")

router = APIRouter(tags=["events"])

PING_SECONDS = 15
REFRESH_SECONDS = 30.0
RETRY_MS = 5000          # browsers reconnect after this long if the connection drops
SEND_TIMEOUT_SECONDS = 30  # a client that stops reading is disconnected instead of piling up

REFRESH_TYPES = frozenset({"settings", "lifecycle"})
RESULT_PUBLIC_KEYS = frozenset({"status", "status_label", "campaign_status", "published", "published_at", "action"})


class EventStreamResponse(EventSourceResponse):
    """EventSourceResponse with its media type on the class, so the OpenAPI document
    describes this endpoint as text/event-stream rather than JSON."""

    media_type = "text/event-stream"


# =============================================================================
# What one subscriber may see
# =============================================================================
@dataclass
class LiveView:
    """The visibility state of one subscriber, re-evaluated on settings/lifecycle events,
    for unknown teams and at least every REFRESH_SECONDS."""

    campaign_id: uuid.UUID
    role: str
    team_ids: frozenset[uuid.UUID]
    status: str
    funding_visibility: str
    funding_threshold: int
    backer_visibility: str
    anonymised: bool
    leaderboard: bool
    totals_visible: bool                       # what THIS viewer sees now (lecturer: always True)
    participants_see_totals: bool              # for the lecturer's banner
    funding_note: str
    hidden_team_ids: frozenset[uuid.UUID] = frozenset()  # investors: low-visibility teams (FR20)
    known_team_ids: frozenset[uuid.UUID] = frozenset()   # every team of the campaign
    loaded_at: float = field(default_factory=time.monotonic)

    @property
    def is_lecturer(self) -> bool:
        return self.role == "lecturer"

    def is_stale(self, now: float | None = None) -> bool:
        return (now if now is not None else time.monotonic()) - self.loaded_at >= REFRESH_SECONDS

    def needs_refresh(self, event: Mapping[str, Any] | None) -> bool:
        """Settings and lifecycle changes can change what the viewer may see; a funding
        event about a team created after the last refresh must be checked for FR20."""
        if event is not None:
            if event.get("type") in REFRESH_TYPES:
                return True
            if self.role == "investor" and event.get("type") == "funding":
                team_id = _as_uuid(_data(event).get("team_id"))
                if team_id is not None and team_id not in self.known_team_ids:
                    return True
        return self.is_stale()

    def backers_visible_for(self) -> str:
        if self.is_lecturer or self.backer_visibility == BackerVisibility.EVERYONE:
            return "all"
        if self.backer_visibility == BackerVisibility.TEAM and self.role == "student" and self.team_ids:
            return "own_team"
        return "none"


@dataclass(frozen=True)
class LiveEvent:
    type: str
    data: dict[str, Any]


def _data(event: Mapping[str, Any]) -> dict[str, Any]:
    data = event.get("data")
    return data if isinstance(data, dict) else {}


def _as_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# =============================================================================
# The per-viewer filter (pure; unit-tested in tests/test_events.py)
# =============================================================================
def _funding_out(data: dict[str, Any], *, team_id: uuid.UUID | None, visible: bool, changed: bool, with_campaign_total: bool) -> dict[str, Any]:
    figures: dict[str, Any] = {}
    if visible and team_id is not None:
        figures = {
            "total": _as_int(data.get("total")),
            "backers": _as_int(data.get("backers")),
            "investments": _as_int(data.get("investments")),
        }
        if with_campaign_total:
            figures["campaign_total"] = _as_int(data.get("campaign_total"))
    payload = LiveFunding(
        team_id=team_id,
        reason=str(data.get("reason") or data.get("change") or "") or None,
        totals_visible=visible,
        visibility_changed=changed,
        **figures,
    )
    return payload.model_dump(mode="json")


def _visibility_notice(visible: bool) -> LiveEvent:
    """A team-less funding event: 'what you may see changed, reload the list'."""
    return LiveEvent("funding", _funding_out({}, team_id=None, visible=visible, changed=True, with_campaign_total=False))


def _filter_funding(data: dict[str, Any], view: LiveView) -> LiveEvent | None:
    team_id = _as_uuid(data.get("team_id"))
    if view.is_lecturer:
        return LiveEvent(
            "funding", _funding_out(data, team_id=team_id, visible=True, changed=False, with_campaign_total=True)
        )
    before = view.totals_visible
    # hidden_until_threshold flips as investments are placed or withdrawn; the event carries
    # the staff count, so the rule is re-applied here exactly as the database applies it.
    now = participant_totals_visible(
        view.funding_visibility, view.status, _as_int(data.get("investments")), view.funding_threshold, current=before
    )
    view.totals_visible = now
    changed = now != before
    hidden_team = view.role == "investor" and team_id in view.hidden_team_ids
    removal = data.get("change") == "team_removed" or data.get("reason") == "team_removed"
    if hidden_team or team_id is None or (not now and not removal):
        return _visibility_notice(now) if changed else None
    return LiveEvent(
        "funding",
        _funding_out(data, team_id=team_id, visible=now, changed=changed, with_campaign_total=view.role == "student"),
    )


def filter_event(event: Mapping[str, Any], view: LiveView) -> LiveEvent | None:
    """The version of `event` this viewer may receive, or None to drop it.

    May update `view.totals_visible` (threshold mode), so call it once per event, in order."""
    kind = str(event.get("type") or "")
    data = _data(event)
    if kind == "funding":
        try:
            return _filter_funding(data, view)
        except ValidationError:  # a malformed producer payload must not kill the stream
            log.warning("dropped malformed funding event: %s", data)
            return None
    if view.is_lecturer:
        if kind in REFRESH_TYPES:
            data = {**data, "participants_see_totals": view.participants_see_totals}
        return LiveEvent(kind, data)
    if kind in REFRESH_TYPES:
        return LiveEvent(kind, {**data, "totals_visible": view.totals_visible})
    if kind == "submission":
        team_id = _as_uuid(data.get("team_id"))
        return LiveEvent(kind, data) if team_id is not None and team_id in view.team_ids else None
    if kind == "results":
        return LiveEvent(kind, {key: value for key, value in data.items() if key in RESULT_PUBLIC_KEYS})
    return None  # judge_progress and anything unknown: staff only


# =============================================================================
# Loading the view (short transactions only)
# =============================================================================
async def _require_live_login(session: AsyncSession, user: CurrentUser) -> None:
    """The sign-in that opened the stream must still be valid (logout, expiry, deactivation)."""
    row = (
        await session.execute(
            select(AuthSession.revoked_at, AuthSession.expires_at, User.is_active)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.id == user.session_id)
        )
    ).first()
    if row is None or row.revoked_at is not None or row.expires_at <= datetime.now(UTC) or not row.is_active:
        raise NotAuthenticated("Your session has ended. Please sign in again.")


def _view_from(campaign: Campaign, s: Scope, teams: list[Any], totals_visible: bool, participants_see: bool) -> LiveView:
    viewer = viewer_from_scope(s)
    hidden = frozenset(team.id for team in teams if team.low_visibility) if s.user.role == "investor" else frozenset()
    if viewer.is_lecturer:
        note = f"You always see funding totals. Participants: {funding_note(campaign, participants_see)}"
    else:
        note = funding_note(campaign, totals_visible)
    return LiveView(
        campaign_id=campaign.id,
        role=s.user.role,
        team_ids=frozenset(s.ctx.team_ids),
        status=campaign.status,
        funding_visibility=campaign.funding_visibility,
        funding_threshold=campaign.funding_threshold,
        backer_visibility=campaign.backer_visibility,
        anonymised=campaign.anonymised_display,
        leaderboard=leaderboard_allowed(viewer, campaign) and totals_visible,
        totals_visible=totals_visible,
        participants_see_totals=participants_see,
        funding_note=note,
        hidden_team_ids=hidden,
        known_team_ids=frozenset(team.id for team in teams),
    )


async def load_view(user: CurrentUser, campaign_id: uuid.UUID) -> LiveView:
    """Authorise the viewer (participant or owning lecturer) and read what they may see.
    Raises the same friendly AppErrors as the JSON endpoints (404, 403 INVESTORS_DISABLED)."""
    async with user_session(user.id, user.role) as (session, ctx):
        s = Scope(session=session, ctx=ctx, user=user, ip=None)
        campaign = await require_campaign_viewer(s, campaign_id)
        await _require_live_login(session, user)
        teams = list((await session.execute(select(Team.id, Team.low_visibility).where(Team.campaign_id == campaign_id))).all())
        totals = await campaign_totals(session, campaign_id)
        visible = viewer_sees_totals(viewer_from_scope(s), campaign, totals)
        participants_see = lecturer_participants_see(campaign, totals) if user.role == "lecturer" else visible
        return _view_from(campaign, s, teams, visible, participants_see)


def hello_payload(view: LiveView) -> dict[str, Any]:
    return LiveHello(
        campaign_id=view.campaign_id,
        campaign_status=view.status,
        role=view.role,
        team_ids=sorted(view.team_ids, key=str),
        totals_visible=view.totals_visible,
        participants_see_totals=view.participants_see_totals if view.is_lecturer else None,
        funding_note=view.funding_note,
        backers_visible_for=view.backers_visible_for(),  # type: ignore[arg-type]
        anonymised=view.anonymised,
        leaderboard_allowed=view.leaderboard,
        ping_seconds=PING_SECONDS,
        server_time=datetime.now(UTC),
    ).model_dump(mode="json")


# =============================================================================
# The stream
# =============================================================================
def _sse(event: str, data: dict[str, Any], *, retry: int | None = None) -> ServerSentEvent:
    return ServerSentEvent(data=json.dumps(data, default=str, separators=(",", ":")), event=event, retry=retry)


async def _next_event(queue: asyncio.Queue[dict[str, Any]], timeout: float) -> dict[str, Any] | None:
    try:
        return await asyncio.wait_for(queue.get(), timeout=timeout)
    except TimeoutError:
        return None


async def event_stream(view: LiveView, user: CurrentUser) -> AsyncIterator[ServerSentEvent]:
    """hello, then the campaign's events filtered for this viewer, until the client leaves
    (sse-starlette cancels the generator) or the viewer loses access (goodbye event)."""
    yield _sse("hello", hello_payload(view), retry=RETRY_MS)
    async with broker.subscribe(view.campaign_id) as queue:
        while True:
            event = await _next_event(queue, REFRESH_SECONDS)
            if view.needs_refresh(event):
                try:
                    fresh = await load_view(user, view.campaign_id)
                except AppError as exc:
                    yield _sse("goodbye", {"code": exc.code, "message": exc.message})
                    return
                if not fresh.is_lecturer and fresh.totals_visible != view.totals_visible:
                    yield _sse("funding", _visibility_notice(fresh.totals_visible).data)
                view = fresh
            if event is None:
                continue
            out = filter_event(event, view)
            if out is not None:
                yield _sse(out.type, out.data)


@router.get(
    "/campaigns/{campaign_id}/events",
    response_class=EventStreamResponse,
    summary="Live campaign events (Server-Sent Events)",
    responses={
        200: {
            "description": (
                "An endless text/event-stream. First `event: hello` (LiveHello), then `funding` (LiveFunding), "
                "`lifecycle`, `settings`, `submission`, `results` and `judge_progress` events filtered for you, "
                "a comment ping every 15 seconds, and `goodbye` if you lose access."
            )
        }
    },
)
async def campaign_events(
    campaign_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles("lecturer", "student", "investor"))],
) -> EventStreamResponse:
    """Open with `new EventSource('/api/campaigns/<id>/events', {withCredentials: true})`.
    Errors before the stream starts (not signed in, not a participant) are normal JSON errors."""
    view = await load_view(user, campaign_id)
    return EventStreamResponse(event_stream(view, user), ping=PING_SECONDS, send_timeout=SEND_TIMEOUT_SECONDS)
