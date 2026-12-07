"""Deleting a campaign: by its lecturer at any stage, and after the retention period ends.

The database does the deleting (pf_purge_campaign, migration 0006), so these tests check
both the API and the guarantees underneath it: every campaign row disappears, including the
append-only ledger and scores; the audit log keeps its record and its hash chain; nobody
else - not another lecturer, not a student, not the application role on its own - can use
the purge.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import pytest

from app.core.storage import get_storage
from app.services.deletion import purge_expired_campaigns
from app.worker.runner import run_pending_jobs
from tests.conftest import login
from tests.test_campaigns import audit_rows, error_of, invest
from tests.test_judge import judged_campaign

# Every table that holds campaign data (the audit log is checked separately: it is kept).
CAMPAIGN_TABLES = (
    "rubrics", "rubric_criteria", "briefs", "notice_acknowledgements", "teams", "team_members", "submissions",
    "document_chunks", "probe_variants", "wallets", "ledger_entries", "coach_sessions", "coach_hints",
    "judge_runs", "judge_scores", "score_overrides", "awards", "lecturer_marks", "citation_audits",
    "campaign_activity", "jobs",
)


async def leftovers(owner_db: asyncpg.Connection, campaign_id: uuid.UUID) -> dict[str, int]:
    counts = {table: await owner_db.fetchval(f"SELECT count(*) FROM {table} WHERE campaign_id = $1", campaign_id)
              for table in CAMPAIGN_TABLES}
    counts["campaigns"] = await owner_db.fetchval("SELECT count(*) FROM campaigns WHERE id = $1", campaign_id)
    return {table: n for table, n in counts.items() if n}


async def busy_campaign(client: Any, factory: Any, owner_db: asyncpg.Connection) -> dict[str, Any]:
    """A judged campaign with an investment, an official run, an evaluation and a stored file."""
    world = await judged_campaign(factory)
    lecturer = world["lecturer"]["id"]
    investor = await factory.user("investor")
    wallet = await factory.wallet(world["campaign"], investor["id"], lecturer, kind="investor")
    await owner_db.execute("UPDATE campaigns SET status = 'funding' WHERE id = $1", world["campaign"])  # reopen
    await invest(owner_db, wallet=wallet, team=world["teams"][0], campaign=world["campaign"], owner=lecturer, amount=50)
    await owner_db.execute("UPDATE campaigns SET status = 'locked' WHERE id = $1", world["campaign"])
    key = f"campaigns/{world['campaign']}/rubric/test-rubric.docx"
    await get_storage().put(key, b"rubric file")
    await owner_db.execute("UPDATE rubrics SET storage_key = $2 WHERE campaign_id = $1", world["campaign"], key)
    await login(client, world["lecturer"]["email"])
    assert (await client.post(f"/api/campaigns/{world['campaign']}/judging/runs")).status_code == 202
    await run_pending_jobs()
    response = await client.post(f"/api/campaigns/{world['campaign']}/evaluation/runs", json={"preset": "quick"})
    assert response.status_code == 202, response.text
    await run_pending_jobs()
    return {**world, "key": key, "title": await owner_db.fetchval("SELECT title FROM campaigns WHERE id = $1", world["campaign"])}


async def test_a_draft_without_participants_is_deleted_after_a_simple_confirmation(client, factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], title="Draft to delete")
    await login(client, lecturer["email"])
    response = await client.request("DELETE", f"/api/campaigns/{campaign}")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "id": str(campaign), "title": "Draft to delete", "teams": 0, "students": 0, "investors": 0,
        "submissions": 0, "investments": 0, "files": 0,
    }
    assert await leftovers(owner_db, campaign) == {}
    error_of(await client.get(f"/api/campaigns/{campaign}"), 404, "NOT_FOUND")
    [entry] = await audit_rows(owner_db, campaign, "campaign.deleted")
    assert entry["payload"]["title"] == "Draft to delete" and entry["payload"]["reason"] == "deleted_by_lecturer"
    assert entry["actor_user_id"] == lecturer["id"]


async def test_a_running_campaign_needs_its_title_and_then_everything_goes(client, factory, owner_db):
    world = await busy_campaign(client, factory, owner_db)
    campaign, title = world["campaign"], world["title"]
    url = f"/api/campaigns/{campaign}"
    preview = (await client.get(f"{url}/deletion-preview")).json()
    assert preview == {
        "title": title, "status": "locked", "confirmation_required": True, "teams": 2, "students": 0,
        "investors": 1, "submissions": 2, "investments": 1,
    }
    error_of(await client.request("DELETE", url), 422, "CONFIRMATION_MISMATCH", "confirm_title")
    error_of(await client.request("DELETE", url, json={"confirm_title": title.upper() + "x"}), 422, "CONFIRMATION_MISMATCH")
    before = await leftovers(owner_db, campaign)
    assert before["ledger_entries"] and before["judge_scores"] and before["probe_variants"]  # append-only rows exist

    response = await client.request("DELETE", url, json={"confirm_title": f"  {title} "})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["teams"] == 2 and body["investors"] == 1 and body["investments"] == 1 and body["submissions"] == 2
    assert body["files"] == 1
    assert await leftovers(owner_db, campaign) == {}
    assert not await get_storage().exists(world["key"])  # removed after the commit

    # The audit log keeps every entry of the campaign, and its hash chain still verifies.
    entries = await audit_rows(owner_db, campaign)
    assert entries[-1]["action"] == "campaign.deleted" and len(entries) > 3
    assert entries[-1]["payload"]["investments"] == 1
    async with owner_db.transaction():
        await owner_db.execute("SELECT set_config('app.role', 'lecturer', true)")
        await owner_db.execute("SELECT set_config('app.tenant_ids', $1, true)", "{" + str(world["lecturer"]["id"]) + "}")
        verify = await owner_db.fetchrow("SELECT * FROM audit_verify_chain($1)", world["lecturer"]["id"])
    assert verify["checked"] >= len(entries) and verify["first_broken_id"] is None


async def test_only_the_owning_lecturer_can_delete(client, factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    student = await factory.user("student")
    await factory.team(campaign, lecturer["id"], members=[student["id"]])
    await login(client, student["email"])
    error_of(await client.request("DELETE", f"/api/campaigns/{campaign}"), 403, "FORBIDDEN")
    other = await factory.user("lecturer")
    await login(client, other["email"])
    error_of(await client.request("DELETE", f"/api/campaigns/{campaign}", json={"confirm_title": "x"}), 404, "NOT_FOUND")
    assert await leftovers(owner_db, campaign)  # untouched


async def test_the_application_role_cannot_purge_on_its_own(factory, owner_db):
    """Defence in depth: neither the purge function nor the trigger exception can be used
    outside the owning lecturer's context, and setting the purge flag by hand gives the
    restricted role no power to delete permanent records."""
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="locked")
    async with owner_db.transaction():
        await owner_db.execute("SET LOCAL ROLE pitchfund_app")
        with pytest.raises(asyncpg.RaiseError, match="PF_FORBIDDEN"):
            await owner_db.fetch("SELECT pf_purge_campaign($1)", campaign)
    async with owner_db.transaction():
        await owner_db.execute("SET LOCAL ROLE pitchfund_app")
        await owner_db.execute("SELECT set_config('app.role', 'student', true)")
        await owner_db.execute("SELECT set_config('app.tenant_ids', $1, true)", "{" + str(lecturer["id"]) + "}")
        with pytest.raises(asyncpg.RaiseError, match="PF_FORBIDDEN"):
            await owner_db.fetch("SELECT pf_purge_campaign($1)", campaign)
    async with owner_db.transaction():
        await owner_db.execute("SET LOCAL ROLE pitchfund_app")
        await owner_db.execute("SELECT set_config('pf.purge_campaign', $1, true)", str(campaign))
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await owner_db.execute("DELETE FROM ledger_entries WHERE campaign_id = $1", campaign)
    async with owner_db.transaction():
        await owner_db.execute("SET LOCAL ROLE pitchfund_app")
        with pytest.raises(asyncpg.RaiseError, match="PF_FORBIDDEN"):
            await owner_db.fetch("SELECT * FROM pf_expired_campaigns()")
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns WHERE id = $1", campaign) == 1


async def test_a_copy_survives_when_its_source_is_deleted(client, factory, owner_db):
    lecturer = await factory.user("lecturer")
    source = await factory.campaign(lecturer["id"], title="Source campaign")
    await login(client, lecturer["email"])
    response = await client.post(f"/api/campaigns/{source}/clone", json={"title": "The copy"})
    assert response.status_code == 201, response.text
    copy = uuid.UUID(response.json()["campaign"]["id"])
    await factory.advance(copy, "archived")  # an archived copy is read-only: it must not block the delete
    assert (await client.request("DELETE", f"/api/campaigns/{source}")).status_code == 200
    row = await owner_db.fetchrow("SELECT status, cloned_from_id FROM campaigns WHERE id = $1", copy)
    assert row["status"] == "archived" and row["cloned_from_id"] == source  # provenance kept as a plain id


async def test_archived_campaigns_are_deleted_when_their_retention_period_ends(factory, owner_db):
    lecturer = await factory.user("lecturer")
    expired = await factory.campaign(lecturer["id"], status="locked", title="Old cohort", retention_days=30)
    kept = await factory.campaign(lecturer["id"], status="locked", title="Recent cohort", retention_days=30)
    live = await factory.campaign(lecturer["id"], status="open", title="Live cohort", retention_days=30)
    await factory.team(expired, lecturer["id"])
    await owner_db.execute(
        "UPDATE campaigns SET status = 'archived', archived_at = now() - interval '31 days' WHERE id = $1", expired
    )
    await owner_db.execute(
        "UPDATE campaigns SET status = 'archived', archived_at = now() - interval '29 days' WHERE id = $1", kept
    )
    assert await purge_expired_campaigns() == 1
    assert await leftovers(owner_db, expired) == {}
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns WHERE id = ANY($1::uuid[])", [kept, live]) == 2
    [entry] = await audit_rows(owner_db, expired, "campaign.deleted")
    assert entry["payload"]["reason"] == "retention_period_ended" and entry["payload"]["teams"] == 1
    assert entry["actor_user_id"] is None and entry["actor_role"] == "system"
    assert await purge_expired_campaigns() == 0  # nothing left to do
