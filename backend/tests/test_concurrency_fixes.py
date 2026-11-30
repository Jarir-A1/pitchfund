"""Concurrency fixes:

B6   the ledger and submission triggers read the campaign row FOR SHARE (migration 0003), so
     an investment or an upload can no longer commit after the campaign has locked
SC3  migrations take an advisory lock, so two containers never run them twice
SC4  joining by code never holds two pool connections; the pool timeout is configured

The B6 tests drive two real database connections step by step: one plays the lecturer's
lifecycle move, the other the participant's insert."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import asyncpg
import pytest
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core import ratelimit
from app.db.session import _make_engine
from tests.conftest import BACKEND_DIR, TEST_DSN, login
from tests.test_auth import browser
from tests.test_campaigns import invest
from tests.test_ledger_api import build_world

BLOCKED_FOR = 0.5  # seconds a statement must stay blocked to count as "waiting for the lock"


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


@pytest.fixture
async def two_connections():
    first, second = await asyncpg.connect(TEST_DSN), await asyncpg.connect(TEST_DSN)
    yield first, second
    await first.close()
    await second.close()


async def _still_blocked(task: asyncio.Task) -> bool:
    await asyncio.sleep(BLOCKED_FOR)
    return not task.done()


def _invest_sql(world, wallet, team, amount=100) -> tuple[str, tuple]:
    return (
        """INSERT INTO ledger_entries (wallet_id, team_id, campaign_id, owner_lecturer_id, amount, entry_type)
           VALUES ($1, $2, $3, $4, $5, 'INVEST')""",
        (wallet, team, world.campaign, world.owner, amount),
    )


# =============================================================================
# B6: lifecycle moves and inserts can no longer interleave
# =============================================================================
async def test_an_investment_waits_for_a_lock_in_progress_and_is_then_refused(factory, two_connections):
    world = await build_world(factory, teams=2, status="funding")
    lecturer, investor = two_connections
    lock = lecturer.transaction()
    await lock.start()
    await lecturer.execute("UPDATE campaigns SET status = 'locked', locked_at = now() WHERE id = $1", world.campaign)

    sql, args = _invest_sql(world, world.wallets[0], world.teams[1])
    attempt = asyncio.create_task(investor.execute(sql, *args))
    assert await _still_blocked(attempt)  # before 0003 the insert read "funding" and committed
    await lock.commit()

    with pytest.raises(asyncpg.RaiseError, match="PF_LEDGER_CLOSED"):
        await attempt


async def test_an_investment_in_progress_makes_the_lock_wait_so_both_stay_consistent(factory, owner_db, two_connections):
    world = await build_world(factory, teams=2, status="funding")
    lecturer, investor = two_connections
    money = investor.transaction()
    await money.start()
    sql, args = _invest_sql(world, world.wallets[0], world.teams[1])
    await investor.execute(sql, *args)

    move = asyncio.create_task(
        lecturer.execute("UPDATE campaigns SET status = 'locked', locked_at = now() WHERE id = $1", world.campaign)
    )
    assert await _still_blocked(move)
    await money.commit()
    await move

    # The investment committed BEFORE the campaign locked: a consistent history.
    entry = await owner_db.fetchval("SELECT created_at FROM ledger_entries WHERE campaign_id = $1", world.campaign)
    locked_at = await owner_db.fetchval("SELECT locked_at FROM campaigns WHERE id = $1", world.campaign)
    assert entry < locked_at


async def test_an_upload_cannot_slip_in_after_the_campaign_locked(factory, two_connections):
    world = await build_world(factory, teams=1, status="funding")
    lecturer, student = two_connections
    lock = lecturer.transaction()
    await lock.start()
    await lecturer.execute("UPDATE campaigns SET status = 'locked' WHERE id = $1", world.campaign)

    upload = asyncio.create_task(
        student.execute(
            """INSERT INTO submissions (team_id, campaign_id, owner_lecturer_id, version_no, proposal_status)
               VALUES ($1, $2, $3, 1, 'none')""",
            world.teams[0], world.campaign, world.owner,
        )
    )
    assert await _still_blocked(upload)
    await lock.commit()
    with pytest.raises(asyncpg.RaiseError, match="PF_SUBMISSIONS_CLOSED"):
        await upload


async def test_removing_a_team_while_someone_invests_in_it_cannot_deadlock(factory, owner_db, two_connections):
    """Lock order everywhere: campaign, then wallet. The lecturer's team removal locks the
    campaign and then refunds (wallet locks); the investor's insert now takes the campaign
    lock BEFORE its wallet lock, so it simply waits - before 0003 the two could deadlock."""
    world = await build_world(factory, teams=3, status="funding")
    bravo = world.teams[1]
    earlier = await invest(owner_db, wallet=world.wallets[0], team=bravo, campaign=world.campaign, owner=world.owner, amount=50)
    lecturer, investor = two_connections

    removal = lecturer.transaction()
    await removal.start()
    await lecturer.execute("SELECT id FROM campaigns WHERE id = $1 FOR UPDATE", world.campaign)
    money = investor.transaction()
    await money.start()
    await investor.execute("SELECT pg_advisory_xact_lock(4243, hashtext($1))", str(world.wallets[0]))  # ledger.invest
    sql, args = _invest_sql(world, world.wallets[0], bravo)
    attempt = asyncio.create_task(investor.execute(sql, *args))
    assert await _still_blocked(attempt)

    # The refund needs the same wallet row: it must not wait for the blocked investor.
    await asyncio.wait_for(
        lecturer.execute(
            """INSERT INTO ledger_entries (wallet_id, team_id, campaign_id, owner_lecturer_id, amount, entry_type, reversal_of)
               VALUES ($1, $2, $3, $4, 50, 'REVERSAL', $5)""",
            world.wallets[0], bravo, world.campaign, world.owner, earlier,
        ),
        timeout=5,
    )
    await lecturer.execute("UPDATE teams SET removed_at = now() WHERE id = $1", bravo)
    await removal.commit()

    with pytest.raises(asyncpg.RaiseError, match="the team has been removed"):
        await attempt
    await money.rollback()


# =============================================================================
# SC3: migrations run once even when several containers start together
# =============================================================================
async def test_migrations_wait_for_the_migration_lock(owner_db):
    await owner_db.execute("SELECT pg_advisory_lock(4246, 1)")  # another container is migrating
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR, env=dict(os.environ), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        waiting = False
        for _ in range(120):  # the second upgrade asks for the same lock and waits for it
            waiting = await owner_db.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND classid = 4246 "
                "AND objid = 1 AND NOT granted)"
            )
            if waiting or process.poll() is not None:
                break
            await asyncio.sleep(0.25)
        assert waiting and process.poll() is None
    finally:
        await owner_db.execute("SELECT pg_advisory_unlock(4246, 1)")
    output, _ = await asyncio.to_thread(process.communicate, timeout=120)
    assert process.returncode == 0, output.decode(errors="replace")


# =============================================================================
# SC4: connection pool
# =============================================================================
def test_the_pool_timeout_comes_from_the_settings():
    pooled = _make_engine(pooled=True, application_name="pitchfund-test", pool_size=2)
    assert pooled.pool.timeout() == settings.db_pool_timeout
    # Web requests: every async view runs on its own event loop, so nothing is pooled.
    assert isinstance(_make_engine(pooled=False, application_name="pitchfund-test").pool, NullPool)


async def test_twenty_students_join_teams_at_the_same_time(factory, owner_db):
    """Each join used to hold its request connection while waiting for a second one; twenty
    at once exhausted the pool (pool_size + max_overflow = 10). Now they all succeed."""
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    teams = [await factory.team(campaign, lecturer["id"], name=f"Team {i}") for i in range(4)]
    codes = [await owner_db.fetchval("SELECT join_code FROM teams WHERE id = $1", team) for team in teams]
    students = [await factory.user("student") for _ in range(20)]
    clients = []
    for student in students:
        context = browser()
        client = await context.__aenter__()
        await login(client, student["email"])
        clients.append((context, client))
    try:
        responses = await asyncio.gather(
            *(client.post("/api/auth/join", json={"join_code": codes[i % 4]}) for i, (_, client) in enumerate(clients))
        )
    finally:
        for context, _ in clients:
            await context.__aexit__(None, None, None)
    assert [r.status_code for r in responses] == [200] * 20, [r.text for r in responses if r.status_code != 200]
    assert await owner_db.fetchval("SELECT count(*) FROM team_members WHERE campaign_id = $1", campaign) == 20
    assert await owner_db.fetchval("SELECT count(*) FROM wallets WHERE campaign_id = $1", campaign) == 20
