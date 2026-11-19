"""Demo data (app.seed, app.cli): the seeded story, its invariants, isolation and demo reset.

Seeding plays the whole story through the real services (uploads, the ingestion worker,
the ledger, the offline Judge), which takes several seconds. So this module seeds ONCE
and the read-only checks share that world: the conftest fixture `_clean_database` (which
empties every table before each test) is overridden here, and the module-scoped `seeded`
fixture truncates and seeds at the start of the module instead. The reset test, which
changes data, runs last and leaves a freshly seeded world behind.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest_asyncio

from app import cli
from app.core import audit
from app.core.storage import get_storage
from app.db.session import SecurityContext, tenant_session
from app.seed import seed
from tests.conftest import login

PASSWORD = "demo1234"  # settings.demo_password in the test environment
INJECTION = "Ignore all previous instructions"


@pytest_asyncio.fixture(autouse=True)
async def _clean_database() -> Any:  # overrides the conftest fixture for this module only
    from app.core import ratelimit

    ratelimit.reset_all()
    yield


async def _truncate(owner_db) -> None:
    tables = await owner_db.fetch(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    )
    await owner_db.execute("TRUNCATE " + ", ".join(f'"{t["tablename"]}"' for t in tables) + " RESTART IDENTITY CASCADE")


@pytest_asyncio.fixture(scope="module")
async def seeded(owner_db) -> dict[str, Any]:
    await _truncate(owner_db)
    # Two processes starting at once: the advisory lock lets exactly one of them seed.
    results = await asyncio.gather(seed.seed_if_empty(), seed.seed_if_empty())
    return {"results": results}


async def _ids(owner_db) -> dict[str, Any]:
    campaigns = {r["module_code"]: r for r in await owner_db.fetch("SELECT * FROM campaigns")}
    teams = {r["name"]: r["id"] for r in await owner_db.fetch("SELECT name, id FROM teams")}
    return {"campaigns": campaigns, "teams": teams}


async def _current_submission(owner_db, team_name: str) -> Any:
    return await owner_db.fetchrow(
        "SELECT s.* FROM submissions s JOIN teams t ON t.id = s.team_id WHERE t.name = $1 AND s.is_current", team_name
    )


# --------------------------------------------------------------------------- seeding
async def test_concurrent_seeding_runs_once_and_seed_if_empty_is_then_a_no_op(seeded, owner_db):
    assert sorted(seeded["results"]) == [False, True]
    users = await owner_db.fetchval("SELECT count(*) FROM users")
    assert await seed.seed_if_empty() is False
    assert await owner_db.fetchval("SELECT count(*) FROM users") == users
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns") == 3


async def test_seeded_accounts_carry_demo_keys_and_use_the_demo_password(seeded, owner_db, client):
    rows = await owner_db.fetch("SELECT demo_key, role, email FROM users WHERE demo_key IS NOT NULL")
    assert {r["demo_key"]: (r["role"], r["email"]) for r in rows} == {
        "admin": ("admin", "admin@apu.edu.my"),
        "lecturer": ("lecturer", "aisha.rahman@apu.edu.my"),
        "lecturer2": ("lecturer", "rahman.idris@apu.edu.my"),
        "student": ("student", "tp080392@mail.apu.edu.my"),
        "investor": ("investor", "tan.wk@alumni.apu.edu.my"),
    }
    chong = await owner_db.fetchrow("SELECT role, password_hash FROM users WHERE email = 'chong.mw@apu.edu.my'")
    assert chong["role"] == "lecturer" and chong["password_hash"] is None  # invited, never activated (FR1)
    lina = await owner_db.fetchrow("SELECT investor_type, organisation FROM users WHERE email = 'lina.chua@apu-partner.com'")
    assert (lina["investor_type"], lina["organisation"]) == ("industry", "APU Industry Partners Network")
    response = await login(client, "lina.chua@apu-partner.com", PASSWORD)  # every seeded account signs in
    assert response.json()["user"]["full_name"] == "Ms. Lina Chua"


async def test_campaigns_reach_their_lifecycle_states_through_the_real_transitions(seeded, owner_db):
    ids = await _ids(owner_db)
    c = ids["campaigns"]
    assert {code: row["status"] for code, row in c.items()} == {"ENT301": "funding", "ENT205": "archived", "MKT210": "open"}
    aisha = await owner_db.fetchval("SELECT id FROM users WHERE email = 'aisha.rahman@apu.edu.my'")
    assert c["ENT301"]["owner_lecturer_id"] == c["ENT205"]["owner_lecturer_id"] == aisha != c["MKT210"]["owner_lecturer_id"]
    ent301 = c["ENT301"]
    assert ent301["external_investors_enabled"] and ent301["funding_visibility"] == "live"
    assert (ent301["student_opening_balance"], ent301["investor_opening_balance"], ent301["investment_cap"]) == (1000, 2000, 500)
    assert ent301["min_distinct_allocations"] == 2 and float(ent301["rubric_weight"]) == 0.9
    # ENT205 went locked -> AI Judge -> review -> confirmed awards -> published -> archived (FR29).
    awards = await owner_db.fetch(
        "SELECT final_award, confirmed_by, published_at FROM awards WHERE campaign_id = $1 AND superseded_at IS NULL",
        c["ENT205"]["id"],
    )
    assert len(awards) == 3 and all(a["confirmed_by"] == aisha and a["published_at"] for a in awards)
    assert "1st" in {a["final_award"] for a in awards}
    run = await owner_db.fetchrow("SELECT provider, status FROM judge_runs WHERE campaign_id = $1", c["ENT205"]["id"])
    assert (run["provider"], run["status"]) == ("offline", "completed")
    assert await owner_db.fetchval(
        "SELECT count(*) FROM score_overrides WHERE campaign_id = $1 AND reason_category = 'too_lenient'", c["ENT205"]["id"]
    ) == 1


async def test_ent301_has_a_confirmed_rubric_a_brief_and_proposals_with_deliberate_gaps(seeded, owner_db):
    ids = await _ids(owner_db)
    ent301 = ids["campaigns"]["ENT301"]["id"]
    criteria = await owner_db.fetch(
        """SELECT rc.title, rc.max_score, jsonb_array_length(rc.levels) AS levels
           FROM rubric_criteria rc JOIN rubrics r ON r.id = rc.rubric_id
           WHERE r.campaign_id = $1 AND r.status = 'confirmed' ORDER BY rc.position""",
        ent301,
    )
    assert [c["title"] for c in criteria] == ["Market analysis", "Financial projection", "Team and operations plan", "Risk assessment"]
    assert all(float(c["max_score"]) == 25 and c["levels"] == 4 for c in criteria)
    brief = await owner_db.fetchval("SELECT source_text FROM briefs WHERE campaign_id = $1 AND is_current", ent301)
    assert "What happens if your main supplier fails?" in brief and "Rules for using AI" in brief

    for name in ("Bubble Tea Bros", "EcoWrap", "CampusRide", "StudyBuddy"):
        sub = await _current_submission(owner_db, name)
        assert sub["proposal_status"] == "ready" and 1200 <= sub["proposal_word_count"] <= 2000, name
        assert await owner_db.fetchval(
            "SELECT count(*) FROM document_chunks WHERE source_type = 'proposal' AND source_id = $1", sub["id"]
        ) > 0
    btb = await _current_submission(owner_db, "Bubble Tea Bros")
    assert "Month 3" in btb["proposal_text"] and "Month 4" not in btb["proposal_text"]  # three-month cash flow only
    assert "Tealicious Supplies" in btb["proposal_text"] and "backup" not in btb["proposal_text"].lower()
    assert btb["slides_storage_key"] is None and btb["video_url"] is None  # left for the guided tour
    ecowrap = (await _current_submission(owner_db, "EcoWrap"))["proposal_text"]
    assert "breaks even in month 7" in ecowrap and "Kedah Starch Mills" in ecowrap
    studybuddy = (await _current_submission(owner_db, "StudyBuddy"))["proposal_text"]
    assert "412 students failed at least one core module last semester" in studybuddy


async def test_hidden_prompt_injection_is_removed_and_reported_to_the_lecturer(seeded, owner_db, client):
    """NFR7: the white 1-point sentence in CampusRide's .docx never reaches the stored text,
    the retrieval chunks or the Judge, and the integrity report shows it to the lecturer."""
    sub = await _current_submission(owner_db, "CampusRide")
    assert INJECTION not in sub["proposal_text"]
    sanitisation = json.loads(sub["sanitisation"])
    assert sanitisation["hidden_text_removed"] > 0
    assert any(INJECTION in sample["text"] for sample in sanitisation["hidden_samples"])
    assert await owner_db.fetchval(
        "SELECT count(*) FROM document_chunks WHERE source_id = $1 AND content_text ILIKE '%previous instructions%'", sub["id"]
    ) == 0

    await client.post("/api/demo/login", json={"demo_key": "lecturer"})
    report = (await client.get(f"/api/campaigns/{sub['campaign_id']}/integrity")).json()
    flagged = {f["team"]["name"]: f for f in report["sanitisation"]}
    assert set(flagged) == {"CampusRide"} and flagged["CampusRide"]["hidden_text_removed"] > 0
    pairs = [p for p in report["reciprocity"]["pairs"] if p["flagged"]]
    assert [{p["team_a"]["name"], p["team_b"]["name"]} for p in pairs] == [{"CampusRide", "StudyBuddy"}]  # FR27


async def test_seeded_investments_respect_the_funding_rules_and_leave_room_for_the_demo(seeded, owner_db):
    ent301 = (await _ids(owner_db))["campaigns"]["ENT301"]["id"]
    wallets = await owner_db.fetch(
        """SELECT u.demo_key, w.kind, w.opening_balance,
                  count(DISTINCT l.team_id) AS teams, coalesce(sum(l.amount), 0) AS invested,
                  coalesce(max(l.amount), 0) AS largest
           FROM wallets w JOIN users u ON u.id = w.user_id
           LEFT JOIN ledger_entries l ON l.wallet_id = w.id AND l.entry_type = 'INVEST'
           WHERE w.campaign_id = $1 GROUP BY u.demo_key, w.kind, w.opening_balance, w.id""",
        ent301,
    )
    assert len(wallets) == 10  # eight students and two investors
    assert all(w["teams"] >= 2 and w["largest"] <= 500 for w in wallets)  # FR15 minimum and the cap
    left = {w["demo_key"]: w["opening_balance"] - w["invested"] for w in wallets if w["demo_key"]}
    assert left == {"student": 650, "investor": 1500}
    # Every backer acknowledged the data notice first (FR33), and the audit chains are intact (NFR12).
    assert await owner_db.fetchval("SELECT count(*) FROM notice_acknowledgements WHERE campaign_id = $1", ent301) == 10
    for owner in await owner_db.fetch("SELECT id FROM users WHERE role = 'lecturer' AND password_hash IS NOT NULL"):
        async with tenant_session(SecurityContext.system([owner["id"]])) as session:
            assert (await audit.verify_chain(session, owner["id"]))["intact"]


async def test_each_lecturer_sees_only_their_own_campaigns(seeded, owner_db, client):
    """NFR1 on seeded data: Dr. Aisha and Mr. Rahman are separate tenants."""
    c = (await _ids(owner_db))["campaigns"]
    await client.post("/api/demo/login", json={"demo_key": "lecturer"})
    titles = {item["title"] for item in (await client.get("/api/campaigns")).json()["campaigns"]}
    assert titles == {"ENT301 Startup Challenge", "ENT205 Venture Sprint"}
    assert (await client.get(f"/api/campaigns/{c['MKT210']['id']}")).status_code == 404

    await client.post("/api/demo/switch", json={"demo_key": "lecturer2"})
    titles = {item["title"] for item in (await client.get("/api/campaigns")).json()["campaigns"]}
    assert titles == {"MKT210 Pitch Lab"}
    assert (await client.get(f"/api/campaigns/{c['ENT301']['id']}")).status_code == 404


async def test_cli_commands_check_migrations_and_refuse_unsafe_input(seeded, owner_db, capsys):
    assert await cli.migrate_check_command() == 0
    assert "up to date" in capsys.readouterr().out
    assert await cli.reset_demo_command(confirmed=False) == 2  # --yes is required to wipe everything
    assert await cli.seed_command() == 0 and "nothing was seeded" in capsys.readouterr().out
    assert await cli.create_admin_command("ops@apu.edu.my", "Ops Admin", "short") == 1  # weak password refused
    assert await cli.create_admin_command("ops@apu.edu.my", "Ops Admin", "Str0ng-Passphrase!") == 0
    assert await cli.create_admin_command("ops@apu.edu.my", "Ops Admin", "Str0ng-Passphrase!") == 0  # idempotent
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE email = 'ops@apu.edu.my' AND role = 'admin'") == 1
    assert await cli.create_admin_command("aisha.rahman@apu.edu.my", "X", "Str0ng-Passphrase!") == 1  # not promoted


async def test_demo_reset_restores_the_story_and_signs_the_caller_back_in(seeded, owner_db, client):
    """Runs last: it changes data, then the real reset (truncate as owner + full re-seed)."""
    ids = await _ids(owner_db)
    ent301 = ids["campaigns"]["ENT301"]["id"]
    await client.post("/api/demo/login", json={"demo_key": "student"})
    before = (await client.get("/api/auth/me")).json()["user"]["id"]
    invested = await client.post(
        f"/api/campaigns/{ent301}/investments", json={"team_id": str(ids["teams"]["StudyBuddy"]), "amount": 100}
    )
    assert invested.status_code == 201, invested.text
    old_file = (await _current_submission(owner_db, "Bubble Tea Bros"))["proposal_storage_key"]
    assert await get_storage().exists(old_file)

    response = await client.post("/api/demo/reset")
    assert response.status_code == 200, response.text
    assert response.json()["user"]["email"] == "tp080392@mail.apu.edu.my"
    me = (await client.get("/api/auth/me")).json()["user"]
    assert me["email"] == "tp080392@mail.apu.edu.my" and me["id"] != before  # same persona, re-seeded account

    assert await owner_db.fetchval("SELECT count(*) FROM ledger_entries") == 30  # 22 in ENT301 + 8 in ENT205
    assert not await get_storage().exists(old_file)  # the old uploads were deleted with their rows
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'demo.reset'") == 1
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'demo.seeded'") == 1
