"""The integrity guarantees of IR Chapter 3 are enforced by the DATABASE, not only by
application code. Every test here goes through the real request path (SET LOCAL ROLE
pitchfund_app + security context) or straight at the database, never through a service."""

from __future__ import annotations

import asyncio
import uuid

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import audit
from app.db.session import SecurityContext, tenant_session, user_session


async def _setup_two_lecturers(factory):
    a = await factory.user("lecturer")
    b = await factory.user("lecturer")
    ca = await factory.campaign(a["id"], title="A's campaign")
    cb = await factory.campaign(b["id"], title="B's campaign")
    ta = await factory.team(ca, a["id"], name="Team A")
    tb = await factory.team(cb, b["id"], name="Team B")
    return a, b, ca, cb, ta, tb


# --------------------------------------------------------------------------- NFR1
async def test_lecturer_query_without_where_clause_sees_only_own_rows(factory):
    a, b, ca, cb, *_ = await _setup_two_lecturers(factory)
    async with user_session(a["id"], "lecturer") as (session, _):
        titles = (await session.execute(text("SELECT title FROM campaigns"))).scalars().all()
        teams = (await session.execute(text("SELECT name FROM teams"))).scalars().all()
    assert titles == ["A's campaign"]
    assert teams == ["Team A"]


async def test_lecturer_cannot_write_into_another_tenant(factory):
    a, b, ca, cb, *_ = await _setup_two_lecturers(factory)
    with pytest.raises(DBAPIError) as err:
        async with user_session(a["id"], "lecturer") as (session, _):
            await session.execute(
                text("INSERT INTO teams (campaign_id, owner_lecturer_id, name, code, join_code) VALUES (:c, :o, 'x', 'T99', 'PF-ZZZZ')"),
                {"c": cb, "o": b["id"]},
            )
    assert "row-level security" in str(err.value).lower()


async def test_admin_sees_no_campaign_content(factory):
    admin = await factory.user("admin")
    await _setup_two_lecturers(factory)
    async with user_session(admin["id"], "admin") as (session, _):
        assert (await session.execute(text("SELECT count(*) FROM campaigns"))).scalar() == 0
        assert (await session.execute(text("SELECT count(*) FROM teams"))).scalar() == 0
        stats = (await session.execute(text("SELECT count(*) FROM admin_platform_stats()"))).scalar()
    assert stats == 2  # counts are allowed, content is not


async def test_student_only_sees_campaigns_they_belong_to(factory):
    lecturer = await factory.user("lecturer")
    c1 = await factory.campaign(lecturer["id"], title="Mine", status="open")
    c2 = await factory.campaign(lecturer["id"], title="Not mine", status="open")
    student = await factory.user("student")
    await factory.team(c1, lecturer["id"], members=[student["id"]])
    await factory.team(c2, lecturer["id"], name="Other cohort team")
    async with user_session(student["id"], "student") as (session, ctx):
        titles = (await session.execute(text("SELECT title FROM campaigns"))).scalars().all()
        teams = (await session.execute(text("SELECT name FROM teams"))).scalars().all()
    assert titles == ["Mine"]
    assert "Other cohort team" not in teams
    assert ctx.campaign_ids == (c1,)


async def test_coaching_is_private_to_the_team(factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    s1, s2 = await factory.user("student"), await factory.user("student")
    t1 = await factory.team(campaign, lecturer["id"], members=[s1["id"]])
    await factory.team(campaign, lecturer["id"], members=[s2["id"]])
    await owner_db.execute(
        """INSERT INTO coach_sessions (team_id, campaign_id, owner_lecturer_id, mode, status, model_provider,
           model_name, prompt_version) VALUES ($1, $2, $3, 'review', 'completed', 'offline', 'm', 'v1')""",
        t1, campaign, lecturer["id"],
    )
    async with user_session(s2["id"], "student") as (session, _):
        assert (await session.execute(text("SELECT count(*) FROM coach_sessions"))).scalar() == 0
    async with user_session(s1["id"], "student") as (session, _):
        assert (await session.execute(text("SELECT count(*) FROM coach_sessions"))).scalar() == 1
    async with user_session(lecturer["id"], "lecturer") as (session, _):
        assert (await session.execute(text("SELECT count(*) FROM coach_sessions"))).scalar() == 1


# --------------------------------------------------------------------------- lifecycle
async def test_lifecycle_rejects_skipping_states(factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"])
    with pytest.raises(asyncpg.RaiseError, match="PF_LIFECYCLE"):
        await owner_db.execute("UPDATE campaigns SET status = 'locked' WHERE id = $1", campaign)


async def test_archived_campaign_is_read_only(factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="archived")
    with pytest.raises(asyncpg.RaiseError, match="PF_"):
        await owner_db.execute("UPDATE campaigns SET title = 'changed' WHERE id = $1", campaign)


async def test_submissions_frozen_once_locked(factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="locked")
    team = await factory.team(campaign, lecturer["id"])
    with pytest.raises(asyncpg.RaiseError, match="PF_SUBMISSIONS_CLOSED"):
        await owner_db.execute(
            "INSERT INTO submissions (team_id, campaign_id, owner_lecturer_id, version_no) VALUES ($1, $2, $3, 1)",
            team, campaign, lecturer["id"],
        )


# --------------------------------------------------------------------------- ledger (NFR2)
async def _funding_setup(factory, *, cap: int = 500, opening: int = 1000, teams: int = 3):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="funding", investment_cap=cap)
    investor = await factory.user("investor")
    wallet = await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor", opening=opening)
    team_ids = [await factory.team(campaign, lecturer["id"]) for _ in range(teams)]
    return lecturer, campaign, investor, wallet, team_ids


async def _invest(user, campaign, owner, wallet, team, amount):
    async with user_session(user["id"], user["role"]) as (session, _):
        result = await session.execute(
            text(
                """INSERT INTO ledger_entries (wallet_id, team_id, campaign_id, owner_lecturer_id, amount, entry_type, actor_user_id)
                   VALUES (:w, :t, :c, :o, :a, 'INVEST', :u) RETURNING id"""
            ),
            {"w": wallet, "t": team, "c": campaign, "o": owner, "a": amount, "u": user["id"]},
        )
        return result.scalar_one()


async def test_ledger_enforces_cap_balance_and_window(factory, owner_db):
    lecturer, campaign, investor, wallet, teams = await _funding_setup(factory, cap=500, opening=700)
    await _invest(investor, campaign, lecturer["id"], wallet, teams[0], 400)
    with pytest.raises(DBAPIError, match="PF_CAP_EXCEEDED"):
        await _invest(investor, campaign, lecturer["id"], wallet, teams[0], 200)  # 600 > cap 500
    with pytest.raises(DBAPIError, match="PF_INSUFFICIENT_BALANCE"):
        await _invest(investor, campaign, lecturer["id"], wallet, teams[1], 400)  # balance is 300
    await factory.advance(campaign, "locked")
    with pytest.raises(DBAPIError, match="PF_LEDGER_CLOSED"):
        await _invest(investor, campaign, lecturer["id"], wallet, teams[2], 10)


async def test_no_self_investment_checked_on_membership(factory):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="funding")
    student = await factory.user("student")
    own_team = await factory.team(campaign, lecturer["id"], members=[student["id"]])
    wallet = await factory.wallet(campaign, student["id"], lecturer["id"])
    with pytest.raises(DBAPIError, match="PF_SELF_INVEST"):
        await _invest(student, campaign, lecturer["id"], wallet, own_team, 100)


async def test_participant_cannot_spend_from_someone_elses_wallet(factory):
    lecturer, campaign, investor, wallet, teams = await _funding_setup(factory)
    other = await factory.user("investor")
    await factory.wallet(campaign, other["id"], lecturer["id"], kind="investor")
    with pytest.raises(DBAPIError, match="row-level security"):
        await _invest(other, campaign, lecturer["id"], wallet, teams[0], 50)


async def test_ledger_rows_are_append_only_and_reversals_mirror(factory, owner_db):
    lecturer, campaign, investor, wallet, teams = await _funding_setup(factory)
    entry = await _invest(investor, campaign, lecturer["id"], wallet, teams[0], 300)
    with pytest.raises(asyncpg.RaiseError, match="PF_APPEND_ONLY"):
        await owner_db.execute("UPDATE ledger_entries SET amount = 1 WHERE id = $1", entry)
    with pytest.raises(asyncpg.RaiseError, match="PF_APPEND_ONLY"):
        await owner_db.execute("DELETE FROM ledger_entries WHERE id = $1", entry)
    insert_reversal = """INSERT INTO ledger_entries (wallet_id, team_id, campaign_id, owner_lecturer_id, amount,
                         entry_type, reversal_of) VALUES ($1, $2, $3, $4, $5, 'REVERSAL', $6)"""
    with pytest.raises(asyncpg.RaiseError, match="PF_REVERSAL_INVALID"):
        await owner_db.execute(insert_reversal, wallet, teams[0], campaign, lecturer["id"], 100, entry)  # wrong amount
    await owner_db.execute(insert_reversal, wallet, teams[0], campaign, lecturer["id"], 300, entry)
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner_db.execute(insert_reversal, wallet, teams[0], campaign, lecturer["id"], 300, entry)  # twice
    balance = await owner_db.fetchval("SELECT balance FROM wallet_balances WHERE wallet_id = $1", wallet)
    assert balance == 1000


async def test_participants_only_see_aggregates_and_respect_visibility(factory, owner_db):
    """FR17/FR18: other people's investments are invisible row by row; totals follow the
    lecturer's visibility setting; named backers need an explicit widening."""
    lecturer, campaign, investor, wallet, teams = await _funding_setup(factory)
    student = await factory.user("student")
    await factory.team(campaign, lecturer["id"], members=[student["id"]])
    await factory.wallet(campaign, student["id"], lecturer["id"])
    await _invest(investor, campaign, lecturer["id"], wallet, teams[0], 250)

    async with user_session(student["id"], "student") as (session, _):
        assert (await session.execute(text("SELECT count(*) FROM ledger_entries"))).scalar() == 0
        assert (await session.execute(text("SELECT count(*) FROM wallets"))).scalar() == 1  # own wallet only
        rows = (await session.execute(text("SELECT * FROM campaign_team_totals(:c)"), {"c": campaign})).all()
    by_team = {r.team_id: r for r in rows}
    assert by_team[teams[0]].total == 250 and by_team[teams[0]].totals_visible is True  # default 'live'
    with pytest.raises(DBAPIError, match="PF_SCOPE"):
        async with user_session(student["id"], "student") as (session, _):
            await session.execute(text("SELECT * FROM team_backers(:t)"), {"t": teams[0]})

    await owner_db.execute("UPDATE campaigns SET funding_visibility = 'lecturer_only' WHERE id = $1", campaign)
    async with user_session(student["id"], "student") as (session, _):
        rows = (await session.execute(text("SELECT * FROM campaign_team_totals(:c)"), {"c": campaign})).all()
    assert all(r.total is None and r.totals_visible is False for r in rows)
    async with user_session(lecturer["id"], "lecturer") as (session, _):
        rows = (await session.execute(text("SELECT * FROM campaign_team_totals(:c)"), {"c": campaign})).all()
        backers = (await session.execute(text("SELECT * FROM team_backers(:t)"), {"t": teams[0]})).all()
    assert {r.team_id: r.total for r in rows}[teams[0]] == 250
    assert backers[0].amount == 250

    await owner_db.execute("UPDATE campaigns SET backer_visibility = 'everyone' WHERE id = $1", campaign)
    async with user_session(student["id"], "student") as (session, _):
        backers = (await session.execute(text("SELECT * FROM team_backers(:t)"), {"t": teams[0]})).all()
    assert len(backers) == 1


async def test_concurrent_investments_never_overdraw(factory, owner_db):
    """Twenty simultaneous V$100 investments from a V$1,000 wallet: exactly ten succeed."""
    lecturer, campaign, investor, wallet, teams = await _funding_setup(factory, cap=500, opening=1000, teams=10)

    async def attempt(i: int) -> bool:
        try:
            await _invest(investor, campaign, lecturer["id"], wallet, teams[i % 10], 100)
            return True
        except DBAPIError as exc:
            assert "PF_INSUFFICIENT_BALANCE" in str(exc) or "PF_CAP_EXCEEDED" in str(exc)
            return False

    results = await asyncio.gather(*(attempt(i) for i in range(20)))
    assert sum(results) == 10
    balance = await owner_db.fetchval("SELECT balance FROM wallet_balances WHERE wallet_id = $1", wallet)
    assert balance == 0


# --------------------------------------------------------------------------- evidence gate (FR24)
async def _gate_setup(factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    team = await factory.team(campaign, lecturer["id"])
    proposal = "Our kiosk serves 8,000 students who pass the Block D walkway every day.\n\nWe sell six drinks."
    submission = await owner_db.fetchval(
        """INSERT INTO submissions (team_id, campaign_id, owner_lecturer_id, version_no, proposal_text, proposal_status)
           VALUES ($1, $2, $3, 1, $4, 'ready') RETURNING id""",
        team, campaign, lecturer["id"], proposal,
    )
    canonical = "C1 - Market analysis\nIdentify the target market size and at least three competitors with pricing."
    rubric = await owner_db.fetchval(
        """INSERT INTO rubrics (campaign_id, owner_lecturer_id, version_no, canonical_text, status)
           VALUES ($1, $2, 1, $3, 'confirmed') RETURNING id""",
        campaign, lecturer["id"], canonical,
    )
    d_start = canonical.index("Identify")
    criterion = await owner_db.fetchval(
        """INSERT INTO rubric_criteria (rubric_id, campaign_id, owner_lecturer_id, code, title, descriptor_text,
           char_start, char_end, max_score, weight, position)
           VALUES ($1, $2, $3, 'C1', 'Market analysis', $4, $5, $6, 25, 1, 1) RETURNING id""",
        rubric, campaign, lecturer["id"], canonical[d_start:], d_start, len(canonical),
    )
    await factory.advance(campaign, "locked")
    run = await owner_db.fetchval(
        """INSERT INTO judge_runs (campaign_id, owner_lecturer_id, provider, model_name, model_family, prompt_version,
           embedding_model, random_seed) VALUES ($1, $2, 'offline', 'm', 'offline', 'judge-v1', 'e', 7) RETURNING id""",
        campaign, lecturer["id"],
    )
    return lecturer, campaign, team, submission, proposal, canonical, criterion, run


async def test_gate_rejects_a_quotation_that_is_not_in_the_proposal(factory, owner_db):
    lecturer, campaign, team, submission, proposal, canonical, criterion, run = await _gate_setup(factory, owner_db)
    r_start = canonical.index("Identify the target market size")
    r_end = r_start + len("Identify the target market size")
    insert = """INSERT INTO judge_scores (run_id, submission_id, criterion_id, team_id, campaign_id, owner_lecturer_id,
                status, score, max_score, rubric_quote, rubric_char_start, rubric_char_end, proposal_quote, char_start, char_end)
                VALUES ($1, $2, $3, $4, $5, $6, 'verified', 20, 25, $7, $8, $9, $10, $11, $12)"""
    fabricated = "Our kiosk serves 9,000 students"
    with pytest.raises(asyncpg.RaiseError, match="PF_GATE_PROPOSAL"):
        await owner_db.execute(insert, run, submission, criterion, team, campaign, lecturer["id"],
                               canonical[r_start:r_end], r_start, r_end, fabricated, 0, len(fabricated))
    real = "Our kiosk serves 8,000 students who pass the Block D walkway every day."
    start = proposal.index(real)
    await owner_db.execute(insert, run, submission, criterion, team, campaign, lecturer["id"],
                           canonical[r_start:r_end], r_start, r_end, real, start, start + len(real))
    verified = await owner_db.fetchval("SELECT quote_verified FROM judge_scores WHERE run_id = $1", run)
    assert verified is True


async def test_gate_rejects_rubric_quote_from_outside_the_criterion(factory, owner_db):
    lecturer, campaign, team, submission, proposal, canonical, criterion, run = await _gate_setup(factory, owner_db)
    header = "C1 - Market analysis"  # in the canonical text, but not in the descriptor span
    real = "We sell six drinks."
    start = proposal.index(real)
    with pytest.raises(asyncpg.RaiseError, match="PF_GATE_RUBRIC"):
        await owner_db.execute(
            """INSERT INTO judge_scores (run_id, submission_id, criterion_id, team_id, campaign_id, owner_lecturer_id,
               status, score, max_score, rubric_quote, rubric_char_start, rubric_char_end, proposal_quote, char_start, char_end)
               VALUES ($1, $2, $3, $4, $5, $6, 'verified', 10, 25, $7, 0, $8, $9, $10, $11)""",
            run, submission, criterion, team, campaign, lecturer["id"], header, len(header), real, start, start + len(real),
        )


async def test_ready_proposal_text_is_immutable(factory, owner_db):
    lecturer, campaign, team, submission, *_ = await _gate_setup(factory, owner_db)
    with pytest.raises(asyncpg.RaiseError, match="PF_SUBMISSION_IMMUTABLE"):
        await owner_db.execute("UPDATE submissions SET proposal_text = 'edited' WHERE id = $1", submission)


# --------------------------------------------------------------------------- awards (FR29)
async def test_award_cannot_be_published_without_human_confirmation(factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"])
    team = await factory.team(campaign, lecturer["id"])
    award = await owner_db.fetchval(
        "INSERT INTO awards (campaign_id, owner_lecturer_id, team_id, scoring_mode) VALUES ($1, $2, $3, 'graded') RETURNING id",
        campaign, lecturer["id"], team,
    )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner_db.execute("UPDATE awards SET published_at = now() WHERE id = $1", award)
    await owner_db.execute(
        "UPDATE awards SET confirmed_by = $2, confirmed_at = now(), published_at = now() WHERE id = $1", award, lecturer["id"]
    )


# --------------------------------------------------------------------------- audit (FR31)
async def test_audit_chain_detects_tampering(factory, owner_db):
    lecturer = await factory.user("lecturer")
    ctx = SecurityContext(user_id=lecturer["id"], role="lecturer", tenant_ids=(lecturer["id"],))
    async with tenant_session(ctx) as session:
        for i in range(3):
            await audit.record(session, ctx, "test.event", owner_lecturer_id=lecturer["id"], payload={"i": i})
    async with tenant_session(ctx) as session:
        assert (await audit.verify_chain(session, lecturer["id"]))["intact"] is True

    # Tamper as a superuser who bypasses the append-only trigger.
    await owner_db.execute("ALTER TABLE audit_log DISABLE TRIGGER trg_append_only")
    try:
        await owner_db.execute("UPDATE audit_log SET payload = '{\"i\": 99}' WHERE id = 2")
    finally:
        await owner_db.execute("ALTER TABLE audit_log ENABLE TRIGGER trg_append_only")
    async with tenant_session(ctx) as session:
        result = await audit.verify_chain(session, lecturer["id"])
    assert result["intact"] is False and result["first_broken_id"] == 2


async def test_audit_cannot_be_written_for_another_tenant(factory):
    a = await factory.user("lecturer")
    b = await factory.user("lecturer")
    ctx = SecurityContext(user_id=a["id"], role="lecturer", tenant_ids=(a["id"],))
    with pytest.raises(DBAPIError, match="PF_AUDIT_SCOPE"):
        async with tenant_session(ctx) as session:
            await audit.record(session, ctx, "test.event", owner_lecturer_id=b["id"])


async def test_app_role_cannot_bypass_audit_function(factory):
    lecturer = await factory.user("lecturer")
    ctx = SecurityContext(user_id=lecturer["id"], role="lecturer", tenant_ids=(lecturer["id"],))
    with pytest.raises(DBAPIError, match="permission denied"):
        async with tenant_session(ctx) as session:
            await session.execute(
                text("INSERT INTO audit_log (action, prev_hash, hash) VALUES ('forged', :h, :h)"), {"h": "0" * 64}
            )


async def test_unique_ids_are_uuid(factory):
    user = await factory.user("student")
    assert isinstance(user["id"], uuid.UUID)
