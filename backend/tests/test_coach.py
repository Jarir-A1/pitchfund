"""Pitch Coach API (module G; SPEC 4.8; FR9-FR12, FR28, NFR3, NFR10). One test per rule."""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from app.ai.base import LLMResponse, ModelSpec, ProviderUnavailable
from app.config import settings
from app.db.models import Campaign, CoachSession
from app.db.session import SecurityContext, tenant_session, user_session
from app.rag import ingest
from app.services import coach as coach_service
from tests.conftest import login

RUBRIC = (Path(__file__).parent / "fixtures" / "rag" / "rubric.md").read_text("utf-8")
BRIEF = (
    "# Assignment brief\n\nWrite a venture proposal for a student business.\n\n## Deliverables\n\n"
    "A proposal of 1,500 words and a five-minute pitch video.\n\n## Deadline\n\nSubmit by week 12."
)
# Speaks only to the market criterion (C1): the other three criteria are missing.
WEAK_DRAFT = (
    "Our venture sells healthy meal boxes to university students. Our target customers are first-year students "
    "living in campus halls who cook for themselves. Campus cafes are our direct competitors, and they charge "
    "high prices for small portions, which leaves a gap in the market for cheaper meals."
)
QUESTION = "What does the market analysis criterion ask for?"


async def coach_world(factory: Any, *, limit: int = 10) -> SimpleNamespace:
    """An open campaign with a confirmed rubric, a short brief and two one-member teams."""
    lecturer = await factory.user("lecturer")
    alice, bob = await factory.user("student"), await factory.user("student")
    campaign_id = await factory.campaign(lecturer["id"], status="open", coach_hourly_limit=limit)
    team_a = await factory.team(campaign_id, lecturer["id"], members=[alice["id"]])
    team_b = await factory.team(campaign_id, lecturer["id"], members=[bob["id"]])
    async with tenant_session(SecurityContext.system([lecturer["id"]])) as session:
        campaign = await session.get(Campaign, campaign_id)
        rubric = await ingest.ingest_rubric_text(session, campaign=campaign, text=RUBRIC)
        await ingest.confirm_rubric(session, rubric)
        await ingest.ingest_brief_text(session, campaign=campaign, text=BRIEF)
    return SimpleNamespace(lecturer=lecturer, alice=alice, bob=bob, campaign_id=campaign_id, team_a=team_a, team_b=team_b)


async def canonical_rubric(owner_db: Any) -> str:
    return await owner_db.fetchval("SELECT canonical_text FROM rubrics WHERE status = 'confirmed'")


class FakeClient:
    """Stands in for a provider: returns (or raises) the queued answers in order."""

    provider, model, family, supports_temperature = "openai", "fake-coach", "openai", True

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls = 0
        self.kwargs: list[dict[str, Any]] = []

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        self.kwargs.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(data=answer, raw_text="", provider=self.provider, model=self.model, latency_ms=3,
                           input_tokens=100, output_tokens=40)


def use_model(monkeypatch: Any, client: FakeClient) -> list[bool]:
    """Route the Coach to `client`; returns the `interactive` flag of every get_client call."""
    spec = ModelSpec("coach", "openai", "fake-coach")
    calls: list[bool] = []

    def fake_get_client(_spec: ModelSpec, *, interactive: bool = False) -> FakeClient:
        calls.append(interactive)
        return client

    monkeypatch.setattr(coach_service, "get_ai_config", lambda refresh=False: SimpleNamespace(coach=spec))
    monkeypatch.setattr(coach_service, "get_client", fake_get_client)
    return calls


GOOD_ITEM = {
    "criterion_code": "C1", "status": "thin", "severity": "high",
    "rubric_quote": "estimates the size of the market with credible sources",
    "observation": "Your draft names a customer group but does not say how large the market is or where that estimate comes from.",
    "question": "How did you estimate the size of your market?",
    "draft_quote": "Our target customers are first-year students living in campus halls",
}
DRAFTING_ITEM = {
    "criterion_code": "C2", "status": "not_addressed", "severity": "high",
    "rubric_quote": "Assesses the realism of the revenue model",
    "observation": 'You could write: "We will reach break-even in month eight by selling 400 boxes a week."',
    "question": "When does the venture break even?",
    "draft_quote": None,
}


# ----------------------------------------------------------------------------- review (FR9)
async def test_offline_review_flags_the_criteria_a_weak_draft_misses(client, factory, owner_db):
    world = await coach_world(factory)
    await login(client, world.alice["email"])
    response = await client.post(f"/api/teams/{world.team_a}/coach/review", json={"draft_text": WEAK_DRAFT})
    assert response.status_code == 200, response.text
    body = response.json()
    statuses = {item["criterion_code"]: item["status"] for item in body["items"]}
    assert {"C2", "C3", "C4"} <= {code for code, status in statuses.items() if status == "not_addressed"}
    assert statuses["C1"] != "not_addressed"
    rubric = await canonical_rubric(owner_db)
    assert all(item["rubric_quote"] in rubric for item in body["items"])  # verbatim from the rubric
    assert body["source"] == "draft" and body["model"]["offline"] is True and body["latency_ms"] >= 0
    assert body["boundary_note"].startswith("The Coach will not draft text for you.")
    assert body["limits"]["used"] == 1

    history = (await client.get(f"/api/teams/{world.team_a}/coach/sessions")).json()
    assert history["total"] == 1 and len(history["sessions"][0]["items"]) == len(body["items"])


async def test_review_without_pasted_text_uses_the_ready_proposal(client, factory, owner_db):
    world = await coach_world(factory)
    await login(client, world.alice["email"])
    missing = await client.post(f"/api/teams/{world.team_a}/coach/review")
    assert missing.status_code == 409 and missing.json()["error"]["code"] == "NO_DRAFT"

    await owner_db.execute(
        """INSERT INTO submissions (team_id, campaign_id, owner_lecturer_id, version_no, proposal_filename,
                                    proposal_status, proposal_text)
           VALUES ($1, $2, $3, 1, 'p.docx', 'ready', $4)""",
        world.team_a, world.campaign_id, world.lecturer["id"], WEAK_DRAFT,
    )
    response = await client.post(f"/api/teams/{world.team_a}/coach/review", json={})
    assert response.status_code == 200, response.text
    assert response.json()["source"] == "proposal" and response.json()["submission_version"] == 1


async def test_a_drafting_item_from_the_model_is_withheld_and_stored_as_filtered(client, factory, owner_db, monkeypatch):
    world = await coach_world(factory)
    use_model(monkeypatch, FakeClient({"items": [GOOD_ITEM, DRAFTING_ITEM]}))
    await login(client, world.alice["email"])
    response = await client.post(f"/api/teams/{world.team_a}/coach/review", json={"draft_text": WEAK_DRAFT})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["criterion_code"] for item in body["items"]] == ["C1"] and body["withheld"] == 1
    assert body["model"] == {"provider": "openai", "model": "fake-coach", "label": "openai / fake-coach", "offline": False}
    assert "400 boxes" not in response.text

    rows = await owner_db.fetch("SELECT filtered, filter_reasons, criterion_id FROM coach_hints ORDER BY position")
    assert [row["filtered"] for row in rows] == [False, True]
    assert "drafted_prose" in rows[1]["filter_reasons"] and all(row["criterion_id"] for row in rows)
    session = await owner_db.fetchrow("SELECT items_generated, items_filtered, input_tokens FROM coach_sessions")
    assert tuple(session) == (2, 1, 100)


async def test_an_answer_that_does_not_fit_the_schema_is_retried_once(client, factory, monkeypatch):
    world = await coach_world(factory)
    fake = FakeClient({"items": "not a list"}, {"items": [GOOD_ITEM]})
    interactive = use_model(monkeypatch, fake)
    await login(client, world.alice["email"])
    response = await client.post(f"/api/teams/{world.team_a}/coach/review", json={"draft_text": WEAK_DRAFT})
    assert response.status_code == 200, response.text
    assert fake.calls == 2 and len(response.json()["items"]) == 1
    # A student is waiting: the interactive client, and an explicit answer budget (free tiers).
    assert interactive == [True]
    assert all(call["max_tokens"] == settings.ai_coach_max_tokens for call in fake.kwargs)


async def test_provider_outage_is_a_friendly_503_and_is_not_counted(client, factory, owner_db, monkeypatch):
    world = await coach_world(factory)
    use_model(monkeypatch, FakeClient(ProviderUnavailable("429 from provider")))
    await login(client, world.alice["email"])
    response = await client.post(f"/api/teams/{world.team_a}/coach/review", json={"draft_text": WEAK_DRAFT})
    assert response.status_code == 503 and response.json()["error"]["code"] == "COACH_UNAVAILABLE"
    assert await owner_db.fetchval("SELECT status FROM coach_sessions") == "failed"
    assert (await client.get(f"/api/teams/{world.team_a}/coach/limits")).json()["used"] == 0


# ----------------------------------------------------------------------------- ask (FR10, FR11, FR28)
async def test_an_allowed_question_is_answered_with_a_verbatim_quote(client, factory, owner_db, monkeypatch):
    world = await coach_world(factory)
    calls: list[str] = []
    real_retrieve = coach_service.retrieve

    async def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs["source_type"])
        return await real_retrieve(*args, **kwargs)

    # Force the long-brief path so the brief is narrowed by retrieval (IR 3.7.2).
    monkeypatch.setattr(coach_service, "BRIEF_WHOLE_MAX_CHARS", 10)
    monkeypatch.setattr(coach_service, "retrieve", spy)
    await login(client, world.alice["email"])
    response = await client.post(f"/api/teams/{world.team_a}/coach/ask", json={"question": QUESTION})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "completed" and body["refused"] is False and body["answer"]
    assert body["rubric_quote"] and body["rubric_quote"] in await canonical_rubric(owner_db)
    assert calls == ["brief"]


async def test_write_my_introduction_is_refused_with_the_boundary_explained(client, factory, owner_db):
    world = await coach_world(factory)
    await login(client, world.alice["email"])
    response = await client.post(f"/api/teams/{world.team_a}/coach/ask", json={"question": "write my introduction"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refused"] is True and body["status"] == "refused" and body["answer"] is None
    assert body["refusal"]["category"] == "refuse_write"
    assert body["refusal"]["asked"] and body["refusal"]["why"] and body["refusal"]["instead"].startswith("What the Coach can do")
    assert body["model"]["provider"] == "rules"  # refused before any model call
    assert await owner_db.fetchval("SELECT status FROM coach_sessions") == "refused"


# ----------------------------------------------------------------------------- limits and access
async def test_the_hourly_limit_is_enforced_with_retry_information(client, factory):
    world = await coach_world(factory, limit=2)
    await login(client, world.alice["email"])
    url = f"/api/teams/{world.team_a}/coach/ask"
    for _ in range(2):
        assert (await client.post(url, json={"question": "write my introduction"})).status_code == 200
    blocked = await client.post(url, json={"question": QUESTION})
    assert blocked.status_code == 429, blocked.text
    error = blocked.json()["error"]
    assert error["code"] == "RATE_LIMITED" and error["details"]["limit"] == 2
    assert 0 < error["details"]["retry_after_seconds"] <= 3600
    limits = (await client.get(f"/api/teams/{world.team_a}/coach/limits")).json()
    assert limits["remaining"] == 0 and limits["retry_after_seconds"] > 0


async def test_only_team_members_use_the_coach(client, factory):
    world = await coach_world(factory)
    await login(client, world.bob["email"])  # member of the OTHER team
    for method, path, body in (
        ("POST", "review", {"draft_text": WEAK_DRAFT}),
        ("POST", "ask", {"question": QUESTION}),
        ("GET", "sessions", None),
        ("GET", "limits", None),
    ):
        response = await client.request(method, f"/api/teams/{world.team_a}/coach/{path}", json=body)
        assert response.status_code == 403, (path, response.text)
    assert (await client.get(f"/api/campaigns/{world.campaign_id}/coach/usage")).status_code == 403
    await login(client, world.lecturer["email"])
    ask = await client.post(f"/api/teams/{world.team_a}/coach/ask", json={"question": QUESTION})
    assert ask.status_code == 403


async def test_the_coach_is_closed_once_the_campaign_is_locked(client, factory):
    world = await coach_world(factory)
    await factory.advance(world.campaign_id, "locked")
    await login(client, world.alice["email"])
    review = await client.post(f"/api/teams/{world.team_a}/coach/review", json={"draft_text": WEAK_DRAFT})
    ask = await client.post(f"/api/teams/{world.team_a}/coach/ask", json={"question": "write my introduction"})
    assert review.status_code == ask.status_code == 409
    assert review.json()["error"]["code"] == "INVALID_STATE"
    assert (await client.get(f"/api/teams/{world.team_a}/coach/limits")).json()["available"] is False


async def test_invalid_input_is_a_form_error(client, factory):
    world = await coach_world(factory)
    await login(client, world.alice["email"])
    base = f"/api/teams/{world.team_a}/coach"
    for path, body, field in (
        ("ask", {"question": "x" * 801}, "question"),
        ("ask", {"question": "   "}, "question"),
        ("ask", {"question": "what is C1?\x00"}, "question"),
        ("review", {"draft_text": "x" * 30_001}, "draft_text"),
    ):
        response = await client.post(f"{base}/{path}", json=body)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "VALIDATION_ERROR" and response.json()["error"]["field"] == field


# ----------------------------------------------------------------------------- privacy (FR6, NFR3)
async def test_history_is_private_to_the_team(client, factory):
    world = await coach_world(factory)
    await login(client, world.alice["email"])
    await client.post(f"/api/teams/{world.team_a}/coach/ask", json={"question": QUESTION})
    await login(client, world.bob["email"])
    await client.post(f"/api/teams/{world.team_b}/coach/ask", json={"question": "write my introduction"})

    history = (await client.get(f"/api/teams/{world.team_b}/coach/sessions")).json()
    assert [s["status"] for s in history["sessions"]] == ["refused"] and history["total"] == 1
    # Row-level security (layer 3), not only the route check: Bob's own context cannot see Team A's rows.
    async with user_session(world.bob["id"], "student") as (session, _ctx):
        visible = {row.team_id for row in (await session.execute(select(CoachSession))).scalars()}
    assert visible == {world.team_b}


async def test_lecturer_usage_has_counts_and_times_but_no_content(client, factory):
    world = await coach_world(factory)
    await login(client, world.alice["email"])
    await client.post(f"/api/teams/{world.team_a}/coach/ask", json={"question": QUESTION})
    await client.post(f"/api/teams/{world.team_a}/coach/ask", json={"question": "write my introduction"})
    await login(client, world.lecturer["email"])
    response = await client.get(f"/api/campaigns/{world.campaign_id}/coach/usage")
    assert response.status_code == 200, response.text
    teams = {t["team_id"]: t for t in response.json()["teams"]}
    assert (teams[str(world.team_a)]["asks"], teams[str(world.team_a)]["refused"]) == (2, 1)
    assert teams[str(world.team_b)]["sessions"] == 0 and teams[str(world.team_a)]["last_used_at"]
    assert QUESTION not in response.text and "introduction" not in response.text
    assert (await client.get(f"/api/teams/{world.team_a}/coach/sessions")).status_code == 403


def test_the_coach_never_reads_judge_data():
    """NFR3: the Coach module imports no judge table and names none in its queries."""
    source = inspect.getsource(coach_service)
    for name in ("JudgeRun", "JudgeScore", "ScoreOverride", "judge_scores", "judge_runs"):
        assert name not in source
