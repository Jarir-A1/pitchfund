"""Module D: the live event stream (SSE) and its per-viewer filter (FR17-FR20, NFR1).

The filter is a pure function, so every visibility rule is unit-tested directly on a
LiveView. One real request then proves the endpoint streams: httpx's ASGITransport
buffers the whole body (an SSE body never ends), so a tiny streaming transport below
hands chunks over as the app sends them and reports a disconnect on close."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.api.routes.events import LiveView, filter_event
from app.core.events import broker
from tests.conftest import login
from tests.test_campaigns import error_of
from tests.test_ledger_api import add_investor, build_world

CAMPAIGN = uuid.UUID(int=1)
MINE, OTHER, HIDDEN = (uuid.UUID(int=n) for n in (2, 3, 4))


def view(role: str, **overrides: Any) -> LiveView:
    fields: dict[str, Any] = {
        "campaign_id": CAMPAIGN,
        "role": role,
        "team_ids": frozenset({MINE}) if role == "student" else frozenset(),
        "status": "funding",
        "funding_visibility": "live",
        "funding_threshold": 10,
        "backer_visibility": "lecturer_only",
        "anonymised": False,
        "leaderboard": role == "lecturer",
        "totals_visible": True,
        "participants_see_totals": True,
        "funding_note": "",
        "hidden_team_ids": frozenset({HIDDEN}) if role == "investor" else frozenset(),
        "known_team_ids": frozenset({MINE, OTHER, HIDDEN}),
    }
    return LiveView(**{**fields, **overrides})


def funding(team: uuid.UUID | None = OTHER, *, investments: int = 3, total: int = 400) -> dict[str, Any]:
    data = {"team_id": str(team) if team else None, "total": total, "backers": 2, "investments": investments,
            "campaign_total": 900, "reason": "invest"}
    return {"type": "funding", "data": data}


# =============================================================================
# The per-viewer filter (pure)
# =============================================================================
def test_lecturer_receives_every_figure():
    out = filter_event(funding(), view("lecturer", funding_visibility="lecturer_only"))
    assert out is not None and out.data["total"] == 400 and out.data["campaign_total"] == 900


def test_student_in_live_mode_receives_team_and_campaign_totals():
    out = filter_event(funding(), view("student"))
    assert out is not None and (out.data["total"], out.data["campaign_total"]) == (400, 900)


def test_investor_never_receives_the_campaign_total_or_low_visibility_teams():
    out = filter_event(funding(), view("investor"))
    assert out is not None and out.data["total"] == 400 and out.data["campaign_total"] is None
    assert filter_event(funding(HIDDEN), view("investor")) is None  # FR20


def test_participants_receive_nothing_per_team_while_totals_are_hidden():
    # Even an event without figures would reveal WHO is being backed (FR17).
    assert filter_event(funding(), view("student", funding_visibility="lecturer_only", totals_visible=False)) is None


def test_reaching_the_funding_threshold_reveals_totals_and_says_so():
    live = view("student", funding_visibility="hidden_until_threshold", funding_threshold=3, totals_visible=False)
    assert filter_event(funding(investments=2), live) is None
    out = filter_event(funding(investments=3), live)
    assert out is not None and out.data["visibility_changed"] is True and out.data["total"] == 400
    assert live.totals_visible is True
    # A withdrawal below the threshold hides totals again: a team-less notice, no figures.
    out = filter_event(funding(investments=2), live)
    assert out is not None and out.data["team_id"] is None and out.data["totals_visible"] is False
    assert out.data["total"] is None


def test_submission_results_and_judge_events_are_reduced_per_viewer():
    submission = {"type": "submission", "data": {"team_id": str(MINE), "status": "ready"}}
    assert filter_event(submission, view("student")) is not None
    assert filter_event(submission, view("student", team_ids=frozenset({OTHER}))) is None
    results = {"type": "results", "data": {"status": "published", "composite": 87.5, "ranking": [1, 2]}}
    assert filter_event(results, view("investor")).data == {"status": "published"}  # investors never get scores
    judge = {"type": "judge_progress", "data": {"done": 3}}
    assert filter_event(judge, view("student")) is None and filter_event(judge, view("lecturer")) is not None
    lifecycle = filter_event({"type": "lifecycle", "data": {"to": "locked"}}, view("student", totals_visible=False))
    assert lifecycle.data == {"to": "locked", "totals_visible": False}


def test_investor_view_refreshes_for_unknown_teams_and_setting_changes():
    investor = view("investor")
    assert investor.needs_refresh(funding(uuid.UUID(int=99))) is True  # a team created after the last refresh
    assert investor.needs_refresh(funding(OTHER)) is False
    assert view("student").needs_refresh({"type": "settings", "data": {}}) is True


# =============================================================================
# One real streaming request
# =============================================================================
class StreamingASGITransport(httpx.AsyncBaseTransport):
    """Minimal ASGI transport that streams the response body and reports a client
    disconnect when the response is closed (enough for one SSE request in a test)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        disconnected = asyncio.Event()
        sent = False

        async def receive() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": request.method,
            "scheme": request.url.scheme, "path": request.url.path, "raw_path": request.url.raw_path.split(b"?")[0],
            "query_string": request.url.query, "root_path": "",
            "headers": [(name.lower(), value) for name, value in request.headers.raw],  # ASGI wants lowercase names
            "server": (request.url.host, request.url.port or 80), "client": ("127.0.0.1", 50000),
        }
        task = asyncio.create_task(self.app(scope, receive, messages.put))
        start = await asyncio.wait_for(messages.get(), timeout=10)

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                while True:
                    message = await messages.get()
                    if message.get("body"):
                        yield message["body"]
                    if not message.get("more_body", False):
                        return

            async def aclose(self) -> None:
                disconnected.set()
                try:
                    await asyncio.wait_for(task, timeout=5)
                except TimeoutError:  # pragma: no cover - the app ignored the disconnect
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

        return httpx.Response(start["status"], headers=start.get("headers", []), stream=Body())


async def first_event(response: httpx.Response) -> tuple[str, dict[str, Any]]:
    name, data = "", ""
    async for line in response.aiter_lines():
        if line.startswith("event:"):
            name = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            data = line.removeprefix("data:").strip()
        elif not line and name:
            return name, json.loads(data)
    raise AssertionError("the stream ended before the first event")


async def test_the_stream_opens_with_a_hello_shaped_for_the_viewer(client, factory, owner_db):
    from app.main import app

    world = await build_world(factory, funding_visibility="lecturer_only")
    await login(client, world.students[0]["email"])
    async with httpx.AsyncClient(
        transport=StreamingASGITransport(app), base_url="http://testserver", cookies=client.cookies
    ) as streaming:
        async with streaming.stream("GET", f"/api/campaigns/{world.campaign}/events") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            name, hello = await asyncio.wait_for(first_event(response), timeout=10)
    assert name == "hello"
    assert hello["role"] == "student" and hello["team_ids"] == [str(world.teams[0])]
    assert hello["totals_visible"] is False and hello["leaderboard_allowed"] is False
    assert hello["participants_see_totals"] is None and hello["ping_seconds"] == 15
    assert broker.subscriber_count() == 0  # closing the connection unsubscribed it


@pytest.mark.parametrize("who", ["outsider", "stranger_lecturer", "disabled_investor", "signed_out"])
async def test_unauthorised_viewers_get_a_json_error_before_any_stream(client, factory, owner_db, who):
    world = await build_world(factory, teams=1, external_investors_enabled=False)
    expected = (404, "NOT_FOUND")
    if who == "outsider":
        await login(client, (await factory.user("student"))["email"])
    elif who == "stranger_lecturer":
        await login(client, (await factory.user("lecturer"))["email"])
    elif who == "disabled_investor":
        await login(client, (await add_investor(factory, world))[0]["email"])
        expected = (403, "INVESTORS_DISABLED")
    else:
        expected = (401, "NOT_AUTHENTICATED")
    error_of(await client.get(f"/api/campaigns/{world.campaign}/events"), *expected)


# =============================================================================
# The stream loop itself (driven directly, events injected into the broker)
# =============================================================================
def notify(campaign: uuid.UUID, event_type: str, data: dict[str, Any]) -> None:
    """Deliver an event exactly as PostgreSQL NOTIFY would hand it to the broker."""
    broker._on_notify(None, 0, "pf_events", json.dumps({"campaign_id": str(campaign), "type": event_type, "data": data}))


async def next_sse(stream: Any) -> asyncio.Future[Any]:
    task = asyncio.ensure_future(anext(stream))
    for _ in range(100):  # wait until the generator has subscribed, then deliver
        if broker.subscriber_count() or task.done():
            break
        await asyncio.sleep(0.01)
    return task


async def test_stream_filters_live_events_and_says_goodbye_when_access_ends(client, factory, owner_db):
    from app.api.deps import CurrentUser
    from app.api.routes.events import event_stream, load_view

    world = await build_world(factory, external_investors_enabled=True)
    investor, wallet = await add_investor(factory, world)
    await owner_db.execute("UPDATE teams SET low_visibility = true WHERE id = $1", world.teams[2])
    await login(client, investor["email"])
    session_id = await owner_db.fetchval("SELECT id FROM auth_sessions WHERE user_id = $1", investor["id"])
    user = CurrentUser(id=investor["id"], role="investor", email=investor["email"], full_name="Ivy", session_id=session_id)

    stream = event_stream(await load_view(user, world.campaign), user)
    try:
        assert json.loads((await anext(stream)).data)["role"] == "investor"
        pending = await next_sse(stream)
        notify(world.campaign, "funding", {"team_id": str(world.teams[2]), "total": 50, "investments": 1})  # FR20: dropped
        notify(world.campaign, "funding", {"team_id": str(world.teams[1]), "total": 70, "investments": 2,
                                          "campaign_total": 120, "reason": "invest"})
        event = await asyncio.wait_for(pending, timeout=5)
        data = json.loads(event.data)
        assert event.event == "funding" and data["team_id"] == str(world.teams[1]) and data["total"] == 70
        assert data["campaign_total"] is None

        # The lecturer removes the investor: the next refresh ends the stream (NFR1).
        await owner_db.execute("UPDATE wallets SET revoked_at = now() WHERE id = $1", wallet)
        pending = await next_sse(stream)
        notify(world.campaign, "settings", {"changed": ["funding_visibility"]})
        event = await asyncio.wait_for(pending, timeout=5)
        assert event.event == "goodbye" and json.loads(event.data)["code"] == "NOT_FOUND"
    finally:
        await stream.aclose()
    assert broker.subscriber_count() == 0
