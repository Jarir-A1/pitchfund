"""Module B: creating campaigns, the role-aware detail view, settings changes (FR32, FR33),
cloning for a new cohort (FR34) and the lecturer overview.

Every test goes through the real HTTP API, so row-level security (NFR1) and the database
triggers are part of what is tested. Setup and checks use the owner connection `owner_db`.

The first section holds small helpers shared by all module-B test files (test_lifecycle,
test_teams, test_investors, test_audit_api import them from here)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import httpx
import pytest

from app.config import settings
from app.core.storage import get_storage, make_key
from tests.conftest import login

LECTURER_NAME = "Dr Aisha Rahman"

# =============================================================================
# Shared helpers for the module-B tests
# =============================================================================
# (code, title, descriptor, max score, weight)
RUBRIC_CRITERIA: tuple[tuple[str, str, str, int, str], ...] = (
    ("C1", "Market analysis", "Identify the target market size and at least three competitors with their pricing.", 25, "0.5"),
    ("C2", "Financial plan", "Present a twelve-month cash flow forecast and explain the break-even point.", 25, "0.5"),
)
BRIEF_SECTIONS: tuple[tuple[str, str], ...] = (
    ("Task", "Pitch a venture that solves a real problem on campus, with a market analysis and a financial plan."),
    ("Submission", "Upload one PDF proposal of at most 2,000 words, your slides and a three-minute video link."),
)


def error_of(response: httpx.Response, status: int, code: str, field: str | None = None) -> dict[str, Any]:
    """Assert a JSON error response and return its `error` object."""
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code, error
    if field is not None:
        assert error["field"] == field, error
    return error


async def make_lecturer(factory: Any, name: str = LECTURER_NAME) -> dict[str, Any]:
    return await factory.user("lecturer", name=name)


async def audit_rows(owner_db: asyncpg.Connection, campaign_id: uuid.UUID, action: str | None = None) -> list[dict[str, Any]]:
    """Audit entries of one campaign, oldest first, with the JSON payload decoded."""
    rows = await owner_db.fetch("SELECT * FROM audit_log WHERE campaign_id = $1 ORDER BY id", campaign_id)
    entries = [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]
    return [e for e in entries if action is None or e["action"] == action]


def embedding_literal(seed: int) -> str:
    """A deterministic vector in pgvector's text format, e.g. '[0.12,-0.3,...]'."""
    values = [round(((seed * 31 + i * 7) % 97) / 97 - 0.5, 4) for i in range(settings.embedding_dim)]
    return "[" + ",".join(str(v) for v in values) + "]"


def rubric_text(criteria: Sequence[tuple[str, str, str, int, str]]) -> tuple[str, list[tuple[int, int]]]:
    """Canonical rubric text plus the [start, end) span of every descriptor in it."""
    text, spans = "", []
    for code, title, descriptor, *_ in criteria:
        if text:
            text += "\n\n"
        text += f"{code} - {title}\n"
        start = len(text)
        text += descriptor
        spans.append((start, len(text)))
    return text, spans


async def _insert_chunk(
    owner_db: asyncpg.Connection,
    *,
    owner_id: uuid.UUID,
    campaign_id: uuid.UUID,
    source_type: str,
    source_id: uuid.UUID,
    criterion_id: uuid.UUID | None,
    index: int,
    heading: str,
    text: str,
    start: int,
    end: int,
) -> None:
    await owner_db.execute(
        """INSERT INTO document_chunks (owner_lecturer_id, campaign_id, source_type, source_id, criterion_id,
               chunk_index, heading, content_text, char_start, char_end, token_count, embedding, embedding_model)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::vector, $13)""",
        owner_id, campaign_id, source_type, source_id, criterion_id, index, heading, text[start:end], start, end,
        len(text[start:end].split()), embedding_literal(index + (100 if source_type == "brief" else 0)),
        settings.embedding_model,
    )


async def seed_rubric(
    owner_db: asyncpg.Connection,
    campaign_id: uuid.UUID,
    owner_id: uuid.UUID,
    *,
    status: str = "confirmed",
    criteria: Sequence[tuple[str, str, str, int, str]] = RUBRIC_CRITERIA,
    chunks: bool = True,
    storage_key: str | None = None,
) -> dict[str, Any]:
    """A current rubric as module F stores it: criteria whose spans point at their
    descriptors in canonical_text, and one retrieval chunk per criterion."""
    canonical, spans = rubric_text(criteria)
    confirmed = status == "confirmed"
    rubric_id = await owner_db.fetchval(
        """INSERT INTO rubrics (campaign_id, owner_lecturer_id, version_no, source_filename, storage_key, mime_type,
               source_text, canonical_text, status, confirmed_by, confirmed_at)
           VALUES ($1, $2, 1, 'rubric.docx', $3, 'application/octet-stream', $4, $5, $6, $7, $8) RETURNING id""",
        campaign_id, owner_id, storage_key, canonical, canonical if confirmed else None, status,
        owner_id if confirmed else None, datetime.now(UTC) if confirmed else None,
    )
    criterion_ids: dict[str, uuid.UUID] = {}
    for position, ((code, title, descriptor, max_score, weight), (start, end)) in enumerate(
        zip(criteria, spans, strict=True), start=1
    ):
        criterion_ids[code] = await owner_db.fetchval(
            """INSERT INTO rubric_criteria (rubric_id, campaign_id, owner_lecturer_id, code, title, descriptor_text,
                   char_start, char_end, max_score, weight, position)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) RETURNING id""",
            rubric_id, campaign_id, owner_id, code, title, descriptor, start, end, Decimal(max_score),
            Decimal(weight), position,
        )
        if chunks:
            await _insert_chunk(
                owner_db, owner_id=owner_id, campaign_id=campaign_id, source_type="rubric", source_id=rubric_id,
                criterion_id=criterion_ids[code], index=position - 1, heading=f"{code} - {title}", text=canonical,
                start=start, end=end,
            )
    return {"id": rubric_id, "canonical": canonical, "criteria": criterion_ids}


async def seed_brief(
    owner_db: asyncpg.Connection,
    campaign_id: uuid.UUID,
    owner_id: uuid.UUID,
    *,
    status: str = "ready",
    chunks: bool = True,
) -> dict[str, Any]:
    """A current assignment brief with one retrieval chunk per heading."""
    text, spans = "", []
    for heading, body in BRIEF_SECTIONS:
        if text:
            text += "\n\n"
        start = len(text)
        text += f"{heading}\n{body}"
        spans.append((heading, start, len(text)))
    brief_id = await owner_db.fetchval(
        """INSERT INTO briefs (campaign_id, owner_lecturer_id, version_no, source_filename, source_text, status)
           VALUES ($1, $2, 1, 'brief.pdf', $3, $4) RETURNING id""",
        campaign_id, owner_id, text, status,
    )
    if chunks:
        for index, (heading, start, end) in enumerate(spans):
            await _insert_chunk(
                owner_db, owner_id=owner_id, campaign_id=campaign_id, source_type="brief", source_id=brief_id,
                criterion_id=None, index=index, heading=heading, text=text, start=start, end=end,
            )
    return {"id": brief_id, "text": text}


async def seed_judge_run(
    owner_db: asyncpg.Connection,
    campaign_id: uuid.UUID,
    owner_id: uuid.UUID,
    *,
    status: str = "completed",
    purpose: str = "official",
    stale: bool = False,
) -> uuid.UUID:
    return await owner_db.fetchval(
        """INSERT INTO judge_runs (campaign_id, owner_lecturer_id, purpose, status, provider, model_name,
               model_family, prompt_version, embedding_model, random_seed, is_stale)
           VALUES ($1, $2, $3, $4, 'offline', 'offline-judge', 'offline', 'judge-v1', $5, 7, $6) RETURNING id""",
        campaign_id, owner_id, purpose, status, settings.embedding_model, stale,
    )


async def seed_submission(
    owner_db: asyncpg.Connection,
    team_id: uuid.UUID,
    campaign_id: uuid.UUID,
    owner_id: uuid.UUID,
    *,
    version: int = 1,
    current: bool = True,
    proposal_status: str = "ready",
    slides: bool = False,
    video: bool = False,
) -> uuid.UUID:
    """A submission version (the campaign must be open or funding: a trigger checks it)."""
    ready = proposal_status == "ready"
    return await owner_db.fetchval(
        """INSERT INTO submissions (team_id, campaign_id, owner_lecturer_id, version_no, is_current,
               proposal_filename, proposal_storage_key, proposal_text, proposal_word_count, proposal_status,
               slides_filename, slides_storage_key, video_url)
           VALUES ($1, $2, $3, $4, $5, 'proposal.pdf', $6, $7, $8, $9, $10, $11, $12) RETURNING id""",
        team_id, campaign_id, owner_id, version, current, f"campaigns/{campaign_id}/proposal/{version}.pdf",
        "Our kiosk serves students on the Block D walkway." if ready else None, 8 if ready else None,
        proposal_status, "slides.pdf" if slides else None,
        f"campaigns/{campaign_id}/slides/{version}.pdf" if slides else None,
        "https://youtu.be/dQw4w9WgXcQ" if video else None,
    )


async def invest(
    owner_db: asyncpg.Connection,
    *,
    wallet: uuid.UUID,
    team: uuid.UUID,
    campaign: uuid.UUID,
    owner: uuid.UUID,
    amount: int,
) -> uuid.UUID:
    """An INVEST row written as the database owner (the ledger trigger still validates it)."""
    return await owner_db.fetchval(
        """INSERT INTO ledger_entries (wallet_id, team_id, campaign_id, owner_lecturer_id, amount, entry_type)
           VALUES ($1, $2, $3, $4, $5, 'INVEST') RETURNING id""",
        wallet, team, campaign, owner, amount,
    )


async def withdraw(owner_db: asyncpg.Connection, entry_id: uuid.UUID) -> uuid.UUID:
    """The REVERSAL row that mirrors an INVEST row."""
    return await owner_db.fetchval(
        """INSERT INTO ledger_entries (wallet_id, team_id, campaign_id, owner_lecturer_id, amount, entry_type, reversal_of)
           SELECT wallet_id, team_id, campaign_id, owner_lecturer_id, amount, 'REVERSAL', id
             FROM ledger_entries WHERE id = $1
           RETURNING id""",
        entry_id,
    )


async def balance_of(owner_db: asyncpg.Connection, wallet_id: uuid.UUID) -> int:
    return int(await owner_db.fetchval("SELECT balance FROM wallet_balances WHERE wallet_id = $1", wallet_id))


ACTIVITY_COUNTERS = ("seq", "funding_seq", "funding_listed_seq", "lifecycle_seq", "submission_seq", "judge_seq",
                     "results_seq", "settings_seq")


async def activity(owner_db: asyncpg.Connection, campaign_id: uuid.UUID) -> dict[str, Any]:
    """The campaign's live-update counters (table campaign_activity, read as the owner);
    all 0 before its first change. `team_submission_seq` maps team id -> uploads."""
    row = await owner_db.fetchrow("SELECT * FROM campaign_activity WHERE campaign_id = $1", campaign_id)
    counters: dict[str, Any] = {name: int(row[name]) if row else 0 for name in ACTIVITY_COUNTERS}
    raw = row["team_submission_seq"] if row else None
    counters["team_submission_seq"] = (json.loads(raw) if isinstance(raw, str) else raw) or {}
    return counters


def moved(before: dict[str, Any], after: dict[str, Any]) -> dict[str, int]:
    """Which counters moved between two activity() readings, and by how much."""
    return {name: after[name] - before[name] for name in ACTIVITY_COUNTERS if after[name] != before[name]}


# =============================================================================
# Creating a campaign (FR2, FR3, FR33)
# =============================================================================
async def test_create_campaign_uses_defaults_and_the_standard_data_notice(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    await login(client, lecturer["email"])

    response = await client.post("/api/campaigns", json={"title": "ENT302 Venture Lab", "module_code": "ENT302"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "draft" and body["status_label"] == "Draft"
    assert body["lecturer_name"] == LECTURER_NAME and body["module_code"] == "ENT302"
    # Defaults from SPEC 4.2 / IR 3.7.5 (0.90 rubric, 0.10 funding).
    assert (body["student_opening_balance"], body["investor_opening_balance"], body["investment_cap"]) == (1000, 2000, 500)
    assert (body["rubric_weight"], body["funding_weight"], body["scoring_mode"]) == (0.9, 0.1, "graded")
    assert body["min_distinct_allocations"] == 3 and body["retention_days"] == 365 and body["settings_version"] == 1
    notice = body["data_notice"]
    assert "to run the ENT302 Venture Lab pitch assignment" in notice
    assert "kept for 365 days after the campaign is archived" in notice
    assert f"ask {LECTURER_NAME} to see or correct your data" in notice
    assert "never used to train or fine-tune any model" in notice
    assert body["viewer"]["role"] == "lecturer" and body["viewer"]["is_owner"] is True
    manage = body["manage"]
    assert manage["reason_required"] is False and manage["locked_fields"] == []
    targets = {t["to"]: t for t in manage["transitions"]}
    assert targets["open"]["allowed"] is False and targets["open"]["problems"]  # no rubric or brief yet
    assert targets["archived"]["allowed"] is True

    stored = await owner_db.fetchrow("SELECT * FROM campaigns WHERE id = $1", uuid.UUID(body["id"]))
    assert stored["owner_lecturer_id"] == lecturer["id"] and stored["data_notice"] == notice
    [created] = await audit_rows(owner_db, stored["id"])
    assert created["action"] == "campaign.created" and created["actor_user_id"] == lecturer["id"]
    assert created["payload"]["settings"]["investment_cap"] == 500


async def test_create_campaign_keeps_custom_settings_and_notice(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    await login(client, lecturer["email"])
    opens = datetime(2027, 2, 1, 9, 0, tzinfo=UTC)
    payload = {
        "title": "Venture Lab",
        "module_code": "  ",
        "opens_at": opens.isoformat(),
        "closes_at": (opens + timedelta(days=21)).isoformat(),
        "investment_cap": 750,
        "student_opening_balance": 0,
        "scoring_mode": "separate_prize",
        "rubric_weight": 1,
        "funding_weight": 0,
        "funding_visibility": "hidden_until_threshold",
        "funding_threshold": 5,
        "anonymised_display": True,
        "external_investors_enabled": True,
        "retention_days": 30,
        "data_notice": "Our own notice for this cohort.",
    }

    response = await client.post("/api/campaigns", json=payload)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["module_code"] is None  # a blank module code is stored as "none"
    assert body["opens_at"].startswith("2027-02-01T09:00") and body["closes_at"].startswith("2027-02-22T09:00")
    assert body["investment_cap"] == 750 and body["student_opening_balance"] == 0
    assert (body["scoring_mode"], body["rubric_weight"], body["funding_weight"]) == ("separate_prize", 1.0, 0.0)
    assert body["funding_visibility"] == "hidden_until_threshold" and body["manage"]["funding_threshold"] == 5
    assert body["anonymised_display"] is True and body["external_investors_enabled"] is True
    assert body["data_notice"] == "Our own notice for this cohort."
    assert await owner_db.fetchval("SELECT module_code FROM campaigns") is None


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"title": None}, "title"),
        ({"title": "   "}, "title"),
        ({"opens_at": "2027-03-10T09:00:00Z", "closes_at": "2027-03-01T09:00:00Z"}, "closes_at"),
        ({"opens_at": "2027-03-10T09:00:00Z", "closes_at": "2027-03-10T09:00:00Z"}, "closes_at"),
        ({"rubric_weight": 0.8, "funding_weight": 0.1}, "funding_weight"),
        ({"rubric_weight": 1.2, "funding_weight": -0.2}, "rubric_weight"),
        ({"rubric_weight": 0.8755, "funding_weight": 0.1245}, "rubric_weight"),
        ({"investment_cap": 0}, "investment_cap"),
        ({"student_opening_balance": -1}, "student_opening_balance"),
        ({"investor_opening_balance": -500}, "investor_opening_balance"),
        ({"min_distinct_allocations": -1}, "min_distinct_allocations"),
        ({"coach_hourly_limit": 0}, "coach_hourly_limit"),
        ({"retention_days": 29}, "retention_days"),
        ({"retention_days": 3651}, "retention_days"),
        ({"funding_visibility": "public"}, "funding_visibility"),
        ({"colour": "blue"}, "colour"),
    ],
)
async def test_create_campaign_rejects_invalid_settings(client, factory, owner_db, changes, field):
    lecturer = await make_lecturer(factory)
    await login(client, lecturer["email"])
    payload = {"title": "Venture Lab", **changes}
    if payload["title"] is None:
        del payload["title"]

    response = await client.post("/api/campaigns", json=payload)

    error = error_of(response, 422, "VALIDATION_ERROR", field)
    assert error["message"] and not error["message"].startswith("Value error")
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns") == 0


async def test_only_lecturers_can_create_campaigns(client, factory):
    anonymous = await client.post("/api/campaigns", json={"title": "Venture Lab"})
    error_of(anonymous, 401, "NOT_AUTHENTICATED")
    for role in ("student", "investor", "admin"):
        user = await factory.user(role)
        await login(client, user["email"])
        error_of(await client.post("/api/campaigns", json={"title": "Venture Lab"}), 403, "FORBIDDEN")


# =============================================================================
# Listing and viewing campaigns
# =============================================================================
async def test_lecturer_lists_only_own_campaigns_with_stats(client, factory, owner_db):
    lecturer, other = await make_lecturer(factory), await factory.user("lecturer")
    closes = datetime.now(UTC) + timedelta(days=5) - timedelta(minutes=1)
    live = await factory.campaign(lecturer["id"], status="funding", title="Alpha cohort", closes_at=closes)
    await factory.campaign(lecturer["id"], title="Draft cohort")
    await factory.campaign(other["id"], title="Someone else's cohort")
    s1, s2, investor = await factory.user("student"), await factory.user("student"), await factory.user("investor")
    t1 = await factory.team(live, lecturer["id"], members=[s1["id"]])
    t2 = await factory.team(live, lecturer["id"], members=[s2["id"]])
    w1 = await factory.wallet(live, s1["id"], lecturer["id"])
    wi = await factory.wallet(live, investor["id"], lecturer["id"], kind="investor", opening=2000)
    await invest(owner_db, wallet=wi, team=t1, campaign=live, owner=lecturer["id"], amount=300)
    await invest(owner_db, wallet=w1, team=t2, campaign=live, owner=lecturer["id"], amount=200)
    await seed_submission(owner_db, t1, live, lecturer["id"])
    await seed_submission(owner_db, t2, live, lecturer["id"], proposal_status="processing")

    await login(client, lecturer["email"])
    response = await client.get("/api/campaigns")

    assert response.status_code == 200, response.text
    items = {c["title"]: c for c in response.json()["campaigns"]}
    assert set(items) == {"Alpha cohort", "Draft cohort"}  # never another lecturer's (NFR1)
    alpha = items["Alpha cohort"]
    assert alpha["status"] == "funding" and alpha["status_label"] == "Funding" and alpha["days_left"] == 5
    assert alpha["stats"] == {
        "teams": 2, "students": 2, "investors": 1, "raised": 500, "proposals_ready": 1, "submissions": 2,
    }
    assert alpha["viewer"] is None and alpha["lecturer_name"] == LECTURER_NAME
    draft = items["Draft cohort"]
    assert draft["days_left"] is None and draft["stats"]["teams"] == 0 and draft["stats"]["raised"] == 0


async def test_participants_list_only_the_campaigns_they_take_part_in(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    mine = await factory.campaign(lecturer["id"], status="open", title="My cohort")
    await factory.campaign(lecturer["id"], status="open", title="Another cohort")
    with_investors = await factory.campaign(lecturer["id"], status="funding", title="Open to investors",
                                            external_investors_enabled=True)
    without_investors = await factory.campaign(lecturer["id"], status="funding", title="Students only")
    student, investor = await factory.user("student"), await factory.user("investor")
    team = await factory.team(mine, lecturer["id"], name="Bubble Tea Bros", members=[student["id"]])
    wallet = await factory.wallet(mine, student["id"], lecturer["id"], opening=1000)
    await factory.wallet(with_investors, investor["id"], lecturer["id"], kind="investor", opening=2000)
    await factory.wallet(without_investors, investor["id"], lecturer["id"], kind="investor", opening=2000)

    team_code = await owner_db.fetchval("SELECT code FROM teams WHERE id = $1", team)

    await login(client, student["email"])
    [item] = (await client.get("/api/campaigns")).json()["campaigns"]
    assert item["title"] == "My cohort" and item["stats"] is None and item["lecturer_name"] == LECTURER_NAME
    assert item["viewer"] == {
        "role": "student", "team_id": str(team), "team_name": "Bubble Tea Bros", "team_code": team_code,
        "wallet_id": str(wallet), "balance": 1000, "invested": 0, "notice_acknowledged": False,
    }

    await login(client, investor["email"])
    titles = [c["title"] for c in (await client.get("/api/campaigns")).json()["campaigns"]]
    assert titles == ["Open to investors"]  # FR20: investor participation is opt-in per campaign

    admin = await factory.user("admin")
    await login(client, admin["email"])
    error_of(await client.get("/api/campaigns"), 403, "FORBIDDEN")  # admins never see campaign content


async def test_campaign_detail_is_role_aware_and_tracks_the_notice(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="open", title="Venture Lab")
    student, outsider = await factory.user("student"), await factory.user("student")
    team = await factory.team(campaign, lecturer["id"], name="Bubble Tea Bros", members=[student["id"]])
    wallet = await factory.wallet(campaign, student["id"], lecturer["id"])
    elsewhere = await factory.campaign(lecturer["id"], status="open")
    await factory.team(elsewhere, lecturer["id"], members=[outsider["id"]])

    await login(client, lecturer["email"])
    as_lecturer = (await client.get(f"/api/campaigns/{campaign}")).json()
    assert as_lecturer["manage"]["reason_required"] is True  # the campaign has left draft (FR32)
    assert as_lecturer["status_description"].startswith("Teams are uploading")

    await login(client, student["email"])
    response = await client.get(f"/api/campaigns/{campaign}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["manage"] is None  # lecturer-only data never reaches participants
    assert body["status_label"] == "Open" and body["status_description"].startswith("Upload your proposal")
    viewer = body["viewer"]
    assert (viewer["role"], viewer["is_owner"], viewer["team_id"], viewer["team_name"]) == (
        "student", False, str(team), "Bubble Tea Bros",
    )
    assert viewer["wallet_id"] == str(wallet) and viewer["notice_version"] == 1 and viewer["notice_acknowledged"] is False

    await owner_db.execute(
        "INSERT INTO notice_acknowledgements (campaign_id, owner_lecturer_id, user_id, settings_version) VALUES ($1, $2, $3, 1)",
        campaign, lecturer["id"], student["id"],
    )
    assert (await client.get(f"/api/campaigns/{campaign}")).json()["viewer"]["notice_acknowledged"] is True

    # A settings change bumps the version: participants must read the rules again (FR33).
    await login(client, lecturer["email"])
    changed = await client.patch(f"/api/campaigns/{campaign}", json={"anonymised_display": True, "reason": "Equity"})
    assert changed.status_code == 200, changed.text
    await login(client, student["email"])
    viewer = (await client.get(f"/api/campaigns/{campaign}")).json()["viewer"]
    assert viewer["notice_version"] == 2 and viewer["notice_acknowledged"] is False

    await login(client, outsider["email"])  # a student of another campaign: invisible (RLS layer 2)
    error_of(await client.get(f"/api/campaigns/{campaign}"), 404, "NOT_FOUND")


async def test_investor_needs_external_investors_switched_on_to_open_a_campaign(client, factory):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding")
    investor = await factory.user("investor")
    await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor")
    await login(client, investor["email"])

    error_of(await client.get(f"/api/campaigns/{campaign}"), 403, "FORBIDDEN")


async def test_another_lecturer_cannot_read_or_change_a_campaign(client, factory, owner_db):
    """NFR1: row-level security makes another lecturer's campaign simply not exist."""
    owner = await make_lecturer(factory)
    intruder = await factory.user("lecturer")
    campaign = await factory.campaign(owner["id"], title="Private cohort", external_investors_enabled=True)
    team = await factory.team(campaign, owner["id"])
    await login(client, intruder["email"])

    requests = [
        ("GET", f"/api/campaigns/{campaign}", None),
        ("PATCH", f"/api/campaigns/{campaign}", {"title": "Hijacked"}),
        ("POST", f"/api/campaigns/{campaign}/transition", {"to": "archived"}),
        ("POST", f"/api/campaigns/{campaign}/clone", {"title": "Copy"}),
        ("GET", f"/api/campaigns/{campaign}/overview", None),
        ("GET", f"/api/campaigns/{campaign}/teams", None),
        ("POST", f"/api/campaigns/{campaign}/teams", {"name": "Spies", "member_emails": ["tp099999@mail.apu.edu.my"]}),
        ("DELETE", f"/api/teams/{team}", None),
        ("GET", f"/api/teams/{team}/room", None),
        ("GET", f"/api/campaigns/{campaign}/investors", None),
        ("POST", f"/api/campaigns/{campaign}/investors",
         {"full_name": "Mole", "email": "mole@example.com", "investor_type": "industry"}),
        ("GET", f"/api/campaigns/{campaign}/audit", None),
        ("GET", f"/api/campaigns/{campaign}/audit/verify", None),
        ("GET", f"/api/campaigns/{campaign}/audit/export.csv", None),
    ]
    for method, path, body in requests:
        response = await client.request(method, path, json=body)
        assert response.status_code == 404, f"{method} {path}: {response.status_code} {response.text}"

    stored = await owner_db.fetchrow("SELECT title, status FROM campaigns WHERE id = $1", campaign)
    assert tuple(stored) == ("Private cohort", "draft")
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns") == 1
    assert await owner_db.fetchval("SELECT count(*) FROM teams WHERE removed_at IS NULL") == 1


# =============================================================================
# Changing settings (FR32)
# =============================================================================
async def test_participants_cannot_change_settings(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="open", external_investors_enabled=True)
    student, investor = await factory.user("student"), await factory.user("investor")
    await factory.team(campaign, lecturer["id"], members=[student["id"]])
    await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor")

    for user in (student, investor):
        await login(client, user["email"])
        response = await client.patch(f"/api/campaigns/{campaign}", json={"investment_cap": 5000, "reason": "Mine"})
        error_of(response, 403, "FORBIDDEN")
    assert await owner_db.fetchval("SELECT investment_cap FROM campaigns") == 500


async def test_settings_change_in_draft_is_audited_with_old_and_new_values(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"])
    await login(client, lecturer["email"])
    closes = datetime(2027, 4, 30, 17, 0, tzinfo=UTC)

    response = await client.patch(
        f"/api/campaigns/{campaign}",
        json={"investment_cap": 800, "rubric_weight": 0.8, "funding_weight": 0.2, "closes_at": closes.isoformat()},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["settings_version"] == 2 and body["campaign"]["settings_version"] == 2
    assert body["changes"]["investment_cap"] == [500, 800]
    assert body["changes"]["rubric_weight"] == [0.9, 0.8] and body["changes"]["funding_weight"] == [0.1, 0.2]
    assert body["changes"]["closes_at"][0] is None and body["changes"]["closes_at"][1].startswith("2027-04-30T17:00")
    # SPEC 4.2: raising the funding weight above 0.10 warns that popularity may outweigh quality.
    assert any("above 10%" in w and "Separate prize mode" in w for w in body["warnings"])
    assert body["campaign"]["manage"]["funding_weight_note"]
    [entry] = await audit_rows(owner_db, campaign, "campaign.settings_changed")
    assert entry["payload"]["changes"]["investment_cap"] == [500, 800]
    assert entry["payload"]["reason"] is None and entry["payload"]["settings_version"] == 2
    assert entry["actor_user_id"] == lecturer["id"]


async def test_settings_change_after_draft_needs_a_reason_and_notifies_viewers(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="open")
    await login(client, lecturer["email"])

    missing = await client.patch(f"/api/campaigns/{campaign}", json={"anonymised_display": True})
    error_of(missing, 422, "REASON_REQUIRED", "reason")
    blank = await client.patch(f"/api/campaigns/{campaign}", json={"anonymised_display": True, "reason": "   "})
    error_of(blank, 422, "REASON_REQUIRED", "reason")
    assert await owner_db.fetchval("SELECT settings_version FROM campaigns") == 1

    before = await activity(owner_db, campaign)
    response = await client.patch(
        f"/api/campaigns/{campaign}", json={"anonymised_display": True, "reason": "Students raised equity concerns"}
    )
    assert response.status_code == 200, response.text
    # Open pages see the change on their next pulse (the settings counter moved at commit).
    assert moved(before, await activity(owner_db, campaign)) == {"seq": 1, "settings_seq": 1}
    assert await owner_db.fetchval("SELECT settings_version FROM campaigns WHERE id = $1", campaign) == 2
    [entry] = await audit_rows(owner_db, campaign, "campaign.settings_changed")
    assert entry["payload"]["reason"] == "Students raised equity concerns"
    assert entry["payload"]["changes"] == {"anonymised_display": [False, True]}


async def test_money_rules_are_locked_once_funding_starts(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding")
    await login(client, lecturer["email"])
    url = f"/api/campaigns/{campaign}"

    for field, value in [
        ("investment_cap", 900),
        ("student_opening_balance", 5000),
        ("investor_opening_balance", 5000),
        ("min_distinct_allocations", 1),
        ("exclude_incomplete_wallets", False),
    ]:
        response = await client.patch(url, json={field: value, "reason": "Change of plan"})
        error = error_of(response, 409, "SETTINGS_LOCKED", field)
        assert "investment window" in error["message"]

    # Other settings can still change, and re-sending an unchanged money value is harmless.
    response = await client.patch(
        url, json={"investment_cap": 500, "funding_visibility": "revealed_at_close", "reason": "Reduce herding"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["changes"] == {"funding_visibility": ["live", "revealed_at_close"]}
    assert "investment_cap" in response.json()["campaign"]["manage"]["locked_fields"]


async def test_scoring_rules_can_change_until_results_are_published(client, factory):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="review")
    await login(client, lecturer["email"])
    url = f"/api/campaigns/{campaign}"

    changed = await client.patch(
        url, json={"scoring_mode": "separate_prize", "rubric_weight": 1, "funding_weight": 0, "reason": "Survey result"}
    )
    assert changed.status_code == 200, changed.text

    await factory.advance(campaign, "published")
    locked = await client.patch(url, json={"rubric_weight": 0.9, "funding_weight": 0.1, "reason": "Back to graded"})
    error_of(locked, 409, "SETTINGS_LOCKED", "rubric_weight")


async def test_archived_campaign_settings_are_read_only(client, factory):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="archived")
    await login(client, lecturer["email"])

    response = await client.patch(f"/api/campaigns/{campaign}", json={"title": "Renamed", "reason": "Typo"})

    error_of(response, 409, "ARCHIVED")


async def test_new_opening_balances_reach_existing_wallets_before_funding(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="open")
    student, default_investor, vip = (await factory.user("student"), await factory.user("investor"),
                                      await factory.user("investor"))
    w_student = await factory.wallet(campaign, student["id"], lecturer["id"], opening=1000)
    w_default = await factory.wallet(campaign, default_investor["id"], lecturer["id"], kind="investor", opening=2000)
    w_custom = await factory.wallet(campaign, vip["id"], lecturer["id"], kind="investor", opening=5000)
    await login(client, lecturer["email"])

    response = await client.patch(
        f"/api/campaigns/{campaign}",
        json={"student_opening_balance": 1500, "investor_opening_balance": 2500, "reason": "Bigger cohort budget"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["wallets_updated"] == 2
    openings = {r["id"]: r["opening_balance"] for r in await owner_db.fetch("SELECT id, opening_balance FROM wallets")}
    # A wallet the lecturer gave a custom amount keeps it.
    assert openings == {w_student: 1500, w_default: 2500, w_custom: 5000}


async def test_settings_changes_are_validated_against_stored_values(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    opens = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)
    campaign = await factory.campaign(lecturer["id"], opens_at=opens, closes_at=opens + timedelta(days=14))
    await login(client, lecturer["email"])
    url = f"/api/campaigns/{campaign}"

    early = await client.patch(url, json={"closes_at": (opens - timedelta(days=1)).isoformat()})
    error_of(early, 422, "VALIDATION_ERROR", "closes_at")
    weights = await client.patch(url, json={"funding_weight": 0.3})  # the stored rubric weight is still 0.9
    assert "add up to 1" in error_of(weights, 422, "VALIDATION_ERROR", "funding_weight")["message"]
    error_of(await client.patch(url, json={"title": None}), 422, "VALIDATION_ERROR", "title")
    error_of(await client.patch(url, json={"investment_cap": -5}), 422, "VALIDATION_ERROR", "investment_cap")
    error_of(await client.patch(url, json={"owner_lecturer_id": str(uuid.uuid4())}), 422, "VALIDATION_ERROR")
    error_of(await client.patch(url, json={"status": "open"}), 422, "VALIDATION_ERROR")  # lifecycle has its own endpoint
    assert await owner_db.fetchval("SELECT settings_version FROM campaigns") == 1


async def test_patch_without_a_real_change_does_nothing(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="open")
    await login(client, lecturer["email"])

    response = await client.patch(f"/api/campaigns/{campaign}", json={"investment_cap": 500, "rubric_weight": 0.9})

    assert response.status_code == 200, response.text
    assert response.json()["changes"] == {} and response.json()["settings_version"] == 1
    assert await audit_rows(owner_db, campaign, "campaign.settings_changed") == []


async def test_standard_notice_follows_title_but_a_custom_notice_is_kept(client, factory):
    lecturer = await make_lecturer(factory)
    await login(client, lecturer["email"])
    created = (await client.post("/api/campaigns", json={"title": "Venture Lab"})).json()
    url = f"/api/campaigns/{created['id']}"

    renamed = (await client.patch(url, json={"title": "Venture Lab 2027", "retention_days": 400})).json()
    assert "to run the Venture Lab 2027 pitch assignment" in renamed["campaign"]["data_notice"]
    assert "kept for 400 days" in renamed["campaign"]["data_notice"]
    assert set(renamed["changes"]) == {"title", "retention_days", "data_notice"}

    await client.patch(url, json={"data_notice": "Custom notice."})
    kept = (await client.patch(url, json={"title": "Venture Lab 2028"})).json()
    assert kept["campaign"]["data_notice"] == "Custom notice."

    reset = (await client.patch(url, json={"data_notice": ""})).json()
    assert "to run the Venture Lab 2028 pitch assignment" in reset["campaign"]["data_notice"]


# =============================================================================
# Cloning for a new cohort (FR34)
# =============================================================================
async def test_clone_copies_settings_confirmed_rubric_brief_and_their_chunks(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    opens = datetime(2026, 9, 1, 9, 0, tzinfo=UTC)
    source = await factory.campaign(
        lecturer["id"], title="ENT302 - 2026", investment_cap=750, anonymised_display=True,
        external_investors_enabled=True, rubric_weight=Decimal("0.8"), funding_weight=Decimal("0.2"),
        opens_at=opens, closes_at=opens + timedelta(days=30),
    )
    storage_key = make_key("campaigns", source, "rubric", "v1", filename="rubric.docx")
    await get_storage().put(storage_key, b"original rubric file")
    rubric = await seed_rubric(owner_db, source, lecturer["id"], storage_key=storage_key)
    brief = await seed_brief(owner_db, source, lecturer["id"])
    student = await factory.user("student")
    await factory.team(source, lecturer["id"], members=[student["id"]])
    await factory.advance(source, "archived")  # cloning works from an archived (read-only) campaign
    await login(client, lecturer["email"])

    response = await client.post(f"/api/campaigns/{source}/clone", json={"title": "ENT302 - 2027"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["copied"] == {"rubric": True, "criteria": 2, "rubric_chunks": 2, "brief": True, "brief_chunks": 2,
                              "files": 1}
    clone = body["campaign"]
    clone_id = uuid.UUID(clone["id"])
    assert clone["status"] == "draft" and clone["title"] == "ENT302 - 2027" and clone["settings_version"] == 1
    assert clone["manage"]["cloned_from_id"] == str(source)
    assert (clone["investment_cap"], clone["anonymised_display"], clone["external_investors_enabled"]) == (750, True, True)
    assert (clone["rubric_weight"], clone["funding_weight"]) == (0.8, 0.2)
    assert clone["opens_at"] is None and clone["closes_at"] is None  # a new cohort gets new dates
    assert "to run the ENT302 - 2027 pitch assignment" in clone["data_notice"]

    new_rubric = await owner_db.fetchrow("SELECT * FROM rubrics WHERE campaign_id = $1", clone_id)
    assert new_rubric["status"] == "confirmed" and new_rubric["is_current"] and new_rubric["version_no"] == 1
    assert new_rubric["canonical_text"] == rubric["canonical"] and new_rubric["confirmed_by"] == lecturer["id"]
    assert new_rubric["storage_key"] != storage_key
    assert await get_storage().get(new_rubric["storage_key"]) == b"original rubric file"

    columns = "code, title, descriptor_text, char_start, char_end, max_score, weight, position"
    old_criteria = await owner_db.fetch(f"SELECT {columns} FROM rubric_criteria WHERE rubric_id = $1 ORDER BY position", rubric["id"])
    new_criteria = await owner_db.fetch(
        f"SELECT id, {columns} FROM rubric_criteria WHERE rubric_id = $1 ORDER BY position", new_rubric["id"]
    )
    assert [tuple(r)[1:] for r in new_criteria] == [tuple(r) for r in old_criteria]
    new_ids = {r["code"]: r["id"] for r in new_criteria}
    assert not set(new_ids.values()) & set(rubric["criteria"].values())

    chunks = await owner_db.fetch(
        """SELECT n.campaign_id, n.criterion_id, n.content_text, n.char_start, n.char_end,
                  n.embedding::text AS vec, o.embedding::text AS old_vec, c.code
             FROM document_chunks n
             JOIN rubric_criteria c ON c.id = n.criterion_id
             JOIN document_chunks o ON o.source_id = $2 AND o.chunk_index = n.chunk_index
            WHERE n.source_type = 'rubric' AND n.source_id = $1""",
        new_rubric["id"], rubric["id"],
    )
    assert len(chunks) == 2
    for chunk in chunks:
        assert chunk["campaign_id"] == clone_id and chunk["criterion_id"] == new_ids[chunk["code"]]
        assert chunk["content_text"] == new_rubric["canonical_text"][chunk["char_start"]:chunk["char_end"]]
        assert chunk["vec"] == chunk["old_vec"]  # embeddings are copied, never recomputed

    new_brief = await owner_db.fetchrow("SELECT * FROM briefs WHERE campaign_id = $1", clone_id)
    assert new_brief["source_text"] == brief["text"] and new_brief["is_current"]
    brief_chunks = await owner_db.fetch(
        """SELECT campaign_id, criterion_id, content_text, char_start, char_end FROM document_chunks
            WHERE source_type = 'brief' AND source_id = $1 ORDER BY chunk_index""",
        new_brief["id"],
    )
    assert [c["content_text"] for c in brief_chunks] == [
        brief["text"][c["char_start"]:c["char_end"]] for c in brief_chunks
    ]
    assert all(c["campaign_id"] == clone_id and c["criterion_id"] is None for c in brief_chunks)

    # Nothing else is copied, and the archived source is untouched (FR34).
    assert await owner_db.fetchval("SELECT count(*) FROM teams WHERE campaign_id = $1", clone_id) == 0
    assert await owner_db.fetchval("SELECT count(*) FROM document_chunks WHERE campaign_id = $1", source) == 4
    assert await owner_db.fetchval("SELECT status FROM campaigns WHERE id = $1", source) == "archived"
    [entry] = await audit_rows(owner_db, clone_id, "campaign.cloned")
    assert entry["payload"]["from_campaign_id"] == str(source) and entry["payload"]["criteria"] == 2


async def test_clone_without_rubric_or_brief_copies_settings_only(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    source = await factory.campaign(lecturer["id"], title="Pilot", investment_cap=300)
    await seed_rubric(owner_db, source, lecturer["id"], status="parsed")  # never confirmed: not copied
    await login(client, lecturer["email"])

    response = await client.post(f"/api/campaigns/{source}/clone", json={"title": "Pilot 2"})

    assert response.status_code == 201, response.text
    assert response.json()["copied"] == {
        "rubric": False, "criteria": 0, "rubric_chunks": 0, "brief": False, "brief_chunks": 0, "files": 0,
    }
    assert response.json()["campaign"]["investment_cap"] == 300
    error_of(await client.post(f"/api/campaigns/{source}/clone", json={"title": " "}), 422, "VALIDATION_ERROR", "title")
    student = await factory.user("student")
    await login(client, student["email"])
    error_of(await client.post(f"/api/campaigns/{source}/clone", json={"title": "Mine"}), 403, "FORBIDDEN")


# =============================================================================
# Lecturer overview
# =============================================================================
async def test_overview_shows_stats_checklist_funding_and_next_step(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(
        lecturer["id"], status="draft", external_investors_enabled=True, min_distinct_allocations=2,
        closes_at=datetime.now(UTC) + timedelta(days=3),
    )
    await seed_rubric(owner_db, campaign, lecturer["id"])
    await seed_brief(owner_db, campaign, lecturer["id"])
    await factory.advance(campaign, "funding")
    s1, s2, investor = await factory.user("student"), await factory.user("student"), await factory.user("investor")
    zeta = await factory.team(campaign, lecturer["id"], name="Zeta Labs", members=[s1["id"]])
    alpha = await factory.team(campaign, lecturer["id"], name="alpha bites", members=[s2["id"]])
    mango = await factory.team(campaign, lecturer["id"], name="Mango Co")
    w1 = await factory.wallet(campaign, s1["id"], lecturer["id"])
    await factory.wallet(campaign, s2["id"], lecturer["id"])
    wi = await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor", opening=2000)
    await invest(owner_db, wallet=wi, team=zeta, campaign=campaign, owner=lecturer["id"], amount=300)
    await invest(owner_db, wallet=wi, team=mango, campaign=campaign, owner=lecturer["id"], amount=200)
    await invest(owner_db, wallet=w1, team=alpha, campaign=campaign, owner=lecturer["id"], amount=100)
    await seed_submission(owner_db, zeta, campaign, lecturer["id"])
    await login(client, lecturer["email"])

    response = await client.get(f"/api/campaigns/{campaign}/overview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "funding" and body["days_left"] == 3
    assert body["stats"] == {
        "teams": 3, "students": 2, "investors": 1, "raised": 600, "investments": 3, "proposals_ready": 1,
        "submissions": 1, "unspent": 900 + 1000 + 1500, "investor_unspent": 1500,
    }
    # FR21: alphabetical (case-insensitive), totals and backers, and no rank or medal anywhere.
    funding = body["funding_by_team"]
    assert [t["name"] for t in funding] == ["alpha bites", "Mango Co", "Zeta Labs"]
    assert [(t["total"], t["backers"], t["investments"]) for t in funding] == [(100, 1, 1), (200, 1, 1), (300, 1, 1)]
    assert not any("rank" in key for t in funding for key in t)
    checklist = {item["key"]: item for item in body["checklist"]}
    assert list(checklist) == ["rubric", "brief", "teams", "investors", "submissions", "closed", "judged", "published"]
    assert [checklist[k]["done"] for k in checklist] == [True, True, True, True, False, False, False, False]
    assert checklist["rubric"]["action"] is None and checklist["submissions"]["action"]["target"] == "teams"
    assert body["checklist_done"] == 4 and body["checklist_total"] == 8
    # FR15: the investor backed 2 teams (complete); the students backed 1 and 0 of the 2 they need.
    completion = body["wallet_completion"]
    assert (completion["total"], completion["complete"], completion["percent"], completion["min_required"]) == (3, 1, 33, 2)
    assert completion["investors"] == {"total": 1, "complete": 1} and completion["students"] == {"total": 2, "complete": 0}
    assert body["next_step"]["key"] == "lock" and body["next_step"]["action"]["target"] == "controls"

    student = s1
    await login(client, student["email"])
    error_of(await client.get(f"/api/campaigns/{campaign}/overview"), 403, "FORBIDDEN")


async def test_overview_next_step_guides_a_new_campaign(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"])
    await login(client, lecturer["email"])
    url = f"/api/campaigns/{campaign}/overview"

    first = (await client.get(url)).json()
    assert first["next_step"]["key"] == "rubric" and first["checklist_done"] == 0
    assert "investors" not in {item["key"] for item in first["checklist"]}  # investors are off by default

    await seed_rubric(owner_db, campaign, lecturer["id"])
    assert (await client.get(url)).json()["next_step"]["key"] == "brief"
    await seed_brief(owner_db, campaign, lecturer["id"])
    assert (await client.get(url)).json()["next_step"]["key"] == "teams"
    await factory.team(campaign, lecturer["id"])
    assert (await client.get(url)).json()["next_step"]["key"] == "open"
