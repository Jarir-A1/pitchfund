"""Module B: forming and managing teams (FR5, SPEC 4.3), private project rooms (FR6),
pitch cards (FR16) and the low-visibility request (FR20).

Team formation creates missing student accounts, wallets (FR13) and invitation emails, so
these tests check the database and the console outbox as well as the API response."""

from __future__ import annotations

import json
import re
import uuid

import pytest

from tests.conftest import login, outbox
from tests.test_campaigns import (
    audit_rows,
    balance_of,
    error_of,
    invest,
    make_lecturer,
    seed_submission,
    sse_events,
    wait_for_event,
    withdraw,
)

JOIN_CODE = re.compile(r"^PF-[A-HJKMNP-Z2-9]{8}$")  # no 0/O/1/I/L (core.security.new_join_code)


def uni(n: int) -> str:
    """A university student address (STUDENT_EMAIL_DOMAINS default: mail.apu.edu.my)."""
    return f"tp{n:06d}@mail.apu.edu.my"


async def _form(client, campaign, name, emails, **extra):
    return await client.post(f"/api/campaigns/{campaign}/teams", json={"name": name, "member_emails": emails, **extra})


async def _lecturer_with_campaign(factory, client, *, status="draft", **fields):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status=status, title="ENT302 Venture Lab", **fields)
    await login(client, lecturer["email"])
    return lecturer, campaign


# =============================================================================
# Forming teams (FR5)
# =============================================================================
async def test_forming_a_team_creates_accounts_wallets_and_invitations(client, factory, owner_db):
    lecturer, campaign = await _lecturer_with_campaign(factory, client, student_opening_balance=1200)
    existing = await factory.user("student", email=uni(70001), name="Amir Hakim")  # already activated

    response = await _form(
        client, campaign, "Bubble Tea Bros", ["TP070002@mail.apu.edu.my", existing["email"], uni(70003)],
        idea="Bubble tea kiosk on the Block D walkway",
    )

    assert response.status_code == 201, response.text
    team, invites = response.json()["team"], response.json()["invites"]
    assert (team["name"], team["code"], team["color_index"]) == ("Bubble Tea Bros", "T01", 0)
    assert JOIN_CODE.match(team["join_code"]) and team["idea"] == "Bubble tea kiosk on the Block D walkway"
    # The first email is the lead; members keep the order the lecturer listed them in.
    assert [(m["email"], m["role_in_team"], m["activated"]) for m in team["members"]] == [
        (uni(70002), "lead", False), (uni(70001), "member", True), (uni(70003), "member", False),
    ]
    assert team["funding"] == {"total": 0, "backers": 0, "investments": 0} and team["submission"] is None
    by_email = {i["email"]: i for i in invites}
    assert by_email[uni(70002)]["created"] is True and by_email[uni(70002)]["needs_activation"] is True
    assert "/invite/" in by_email[uni(70002)]["dev_link"]
    assert by_email[uni(70001)]["created"] is False and by_email[uni(70001)]["dev_link"].endswith("/login")

    users = await owner_db.fetch("SELECT email, role, password_hash FROM users WHERE email LIKE 'tp%' ORDER BY email")
    assert [(u["email"], u["role"], u["password_hash"] is None) for u in users] == [
        (uni(70001), "student", False), (uni(70002), "student", True), (uni(70003), "student", True),
    ]
    wallets = await owner_db.fetch("SELECT kind, opening_balance, revoked_at FROM wallets WHERE campaign_id = $1", campaign)
    assert [(w["kind"], w["opening_balance"], w["revoked_at"]) for w in wallets] == [("student", 1200, None)] * 3

    mails = await outbox(owner_db)
    assert sorted(mail.to for mail in mails) == [uni(70001), uni(70002), uni(70003)]
    for mail in mails:
        assert mail.subject == "You are in team Bubble Tea Bros - ENT302 Venture Lab"
        assert '"Bubble Tea Bros" (T01)' in mail.text and "ENT302 Venture Lab" in mail.text
    [entry] = await audit_rows(owner_db, campaign, "team.formed")
    assert entry["payload"]["members"] == [uni(70002), uni(70001), uni(70003)]
    assert entry["payload"]["accounts_created"] == 2


async def test_team_codes_are_sequential_and_never_reused(client, factory, owner_db):
    _, campaign = await _lecturer_with_campaign(factory, client, status="open")

    first = (await _form(client, campaign, "Alpha", [uni(1)])).json()["team"]
    second = (await _form(client, campaign, "Beta", [uni(2)])).json()["team"]
    assert (await client.delete(f"/api/teams/{second['id']}")).status_code == 200
    third = (await _form(client, campaign, "Gamma", [uni(3)])).json()["team"]
    again = (await _form(client, campaign, "Beta", [uni(4)])).json()["team"]  # a removed team's name is free

    # FR19: "Team T02" always means the same team, so a removed team's code is never reused.
    assert [t["code"] for t in (first, second, third, again)] == ["T01", "T02", "T03", "T04"]
    assert [t["color_index"] for t in (first, second, third, again)] == [0, 1, 2, 3]
    assert len({t["join_code"] for t in (first, second, third, again)}) == 4


@pytest.mark.parametrize(
    ("emails", "code", "field"),
    [
        (["someone@gmail.com"], "NOT_UNIVERSITY_EMAIL", "member_emails.0"),
        ([uni(1), "tp000002@student.example.com"], "NOT_UNIVERSITY_EMAIL", "member_emails.1"),
        ([], "VALIDATION_ERROR", "member_emails"),
        ([uni(1), uni(1).upper()], "VALIDATION_ERROR", "member_emails"),
        (["not-an-email"], "VALIDATION_ERROR", "member_emails"),
        ([uni(n) for n in range(1, 12)], "VALIDATION_ERROR", "member_emails"),
    ],
)
async def test_forming_a_team_validates_member_emails(client, factory, owner_db, emails, code, field):
    _, campaign = await _lecturer_with_campaign(factory, client)

    response = await _form(client, campaign, "Alpha", emails)

    assert error_of(response, 422, code, field)["message"]
    assert await owner_db.fetchval("SELECT count(*) FROM teams") == 0
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE role = 'student'") == 0
    assert await outbox(owner_db) == []


async def test_forming_a_team_validates_name_and_account_roles(client, factory, owner_db):
    _, campaign = await _lecturer_with_campaign(factory, client)
    staff = await factory.user("lecturer", email="lim@mail.apu.edu.my")

    error_of(await _form(client, campaign, "  ", [uni(1)]), 422, "VALIDATION_ERROR", "name")
    error_of(await _form(client, campaign, "x" * 121, [uni(1)]), 422, "VALIDATION_ERROR", "name")
    role = error_of(await _form(client, campaign, "Alpha", [uni(1), staff["email"]]), 409, "EMAIL_ROLE_CONFLICT")
    assert role["field"] == "member_emails.1" and "lecturer account" in role["message"]

    assert (await _form(client, campaign, "Alpha", [uni(1)])).status_code == 201
    taken = error_of(await _form(client, campaign, "ALPHA", [uni(2)]), 409, "TEAM_NAME_TAKEN", "name")
    assert "already exists" in taken["message"]
    assert await owner_db.fetchval("SELECT count(*) FROM teams") == 1


async def test_a_student_already_in_a_team_is_refused_with_the_team_name(client, factory, owner_db):
    lecturer, campaign = await _lecturer_with_campaign(factory, client, status="open")
    student = await factory.user("student", email=uni(5))
    assert (await _form(client, campaign, "Alpha", [student["email"]])).status_code == 201
    await owner_db.execute("DELETE FROM email_outbox")

    response = await _form(client, campaign, "Beta", [uni(6), student["email"]])

    error = error_of(response, 409, "ALREADY_IN_TEAM", "member_emails.1")
    assert "'Alpha'" in error["message"] and error["details"]["team_name"] == "Alpha"
    # Nothing from the refused request survives: no team, no new account, no email.
    assert await owner_db.fetchval("SELECT count(*) FROM teams WHERE name = 'Beta'") == 0
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE email = $1", uni(6)) == 0
    assert await outbox(owner_db) == []

    # One team per campaign: the same student may join a team in another campaign (FR5).
    other = await factory.campaign(lecturer["id"], title="Another module")
    assert (await _form(client, other, "Gamma", [student["email"]])).status_code == 201


async def test_team_management_needs_the_owning_lecturer_and_a_running_campaign(client, factory, owner_db):
    lecturer, campaign = await _lecturer_with_campaign(factory, client, status="open")
    team = (await _form(client, campaign, "Alpha", [uni(1), uni(2)])).json()["team"]
    member_id = team["members"][1]["user_id"]
    await factory.advance(campaign, "locked")

    attempts = [
        await _form(client, campaign, "Late team", [uni(3)]),
        await client.delete(f"/api/teams/{team['id']}"),
        await client.post(f"/api/teams/{team['id']}/members", json={"email": uni(4)}),
        await client.delete(f"/api/teams/{team['id']}/members/{member_id}"),
        await client.post(f"/api/teams/{team['id']}/join-code/regenerate"),
        await client.patch(f"/api/teams/{team['id']}", json={"name": "Renamed"}),
    ]
    for response in attempts:
        assert "Locked" in error_of(response, 409, "INVALID_STATE")["message"]

    student = await factory.user("student")
    await login(client, student["email"])
    error_of(await _form(client, campaign, "Mine", [uni(9)]), 403, "FORBIDDEN")
    error_of(await client.get(f"/api/campaigns/{campaign}/teams"), 403, "FORBIDDEN")
    assert await owner_db.fetchval("SELECT count(*) FROM teams WHERE removed_at IS NULL") == 1


# =============================================================================
# The lecturer's team table
# =============================================================================
async def test_team_table_shows_members_submission_and_funding(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding")
    s1 = await factory.user("student", name="Amir Hakim")
    s2 = await factory.user("student", name="Mei Ling", password=None)  # invited, not activated yet
    s3, investor = await factory.user("student"), await factory.user("investor")
    team_a = await factory.team(campaign, lecturer["id"], name="Bubble Tea Bros", members=[s1["id"], s2["id"]])
    team_b = await factory.team(campaign, lecturer["id"], name="Campus Cycles", members=[s3["id"]])
    w3 = await factory.wallet(campaign, s3["id"], lecturer["id"])
    wi = await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor", opening=2000)
    await seed_submission(owner_db, team_a, campaign, lecturer["id"], version=1, current=False)
    await seed_submission(owner_db, team_a, campaign, lecturer["id"], version=2, slides=True, video=True)
    await invest(owner_db, wallet=wi, team=team_a, campaign=campaign, owner=lecturer["id"], amount=300)
    await invest(owner_db, wallet=w3, team=team_a, campaign=campaign, owner=lecturer["id"], amount=100)
    await owner_db.execute("UPDATE teams SET low_visibility = true WHERE id = $1", team_a)
    await login(client, lecturer["email"])

    response = await client.get(f"/api/campaigns/{campaign}/teams")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "funding" and body["can_edit"] is True
    rows = {row["id"]: row for row in body["teams"]}
    a, b = rows[str(team_a)], rows[str(team_b)]
    assert [(m["full_name"], m["role_in_team"], m["activated"]) for m in a["members"]] == [
        ("Amir Hakim", "lead", True), ("Mei Ling", "member", False),
    ]
    assert a["submission"]["version_no"] == 2 and a["submission"]["proposal"] is True
    assert a["submission"]["proposal_status"] == "ready" and a["submission"]["slides"] is True
    assert a["submission"]["video"] is True
    assert a["funding"] == {"total": 400, "backers": 2, "investments": 2} and a["low_visibility"] is True
    assert b["submission"] is None and b["funding"] == {"total": 0, "backers": 0, "investments": 0}
    assert JOIN_CODE.match(a["join_code"]) and a["removed_at"] is None


# =============================================================================
# Removing a team refunds its backers (SPEC 4.3)
# =============================================================================
async def test_removing_a_team_refunds_every_live_investment_into_it(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding")
    m1, m2, investor = await factory.user("student"), await factory.user("student"), await factory.user("investor")
    doomed = await factory.team(campaign, lecturer["id"], name="Doomed", members=[m1["id"]])
    survivor = await factory.team(campaign, lecturer["id"], name="Survivor", members=[m2["id"]])
    w1 = await factory.wallet(campaign, m1["id"], lecturer["id"])
    w2 = await factory.wallet(campaign, m2["id"], lecturer["id"])
    wi = await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor", opening=2000)
    live_1 = await invest(owner_db, wallet=wi, team=doomed, campaign=campaign, owner=lecturer["id"], amount=300)
    withdrawn = await invest(owner_db, wallet=wi, team=doomed, campaign=campaign, owner=lecturer["id"], amount=100)
    await withdraw(owner_db, withdrawn)
    live_2 = await invest(owner_db, wallet=w2, team=doomed, campaign=campaign, owner=lecturer["id"], amount=200)
    await invest(owner_db, wallet=w1, team=survivor, campaign=campaign, owner=lecturer["id"], amount=150)
    await login(client, lecturer["email"])

    async with sse_events() as received:
        response = await client.delete(f"/api/teams/{doomed}")
        assert response.status_code == 200, response.text
        event = await wait_for_event(received, "funding")

    assert response.json() == {
        "team_id": str(doomed), "name": "Doomed", "refunded_investments": 2, "refunded_amount": 500, "members_removed": 1,
    }
    reversals = await owner_db.fetch(
        "SELECT reversal_of, wallet_id, amount, actor_user_id FROM ledger_entries WHERE entry_type = 'REVERSAL' AND reversal_of <> $1",
        withdrawn,
    )
    assert {(r["reversal_of"], r["wallet_id"], r["amount"]) for r in reversals} == {(live_1, wi, 300), (live_2, w2, 200)}
    assert all(r["actor_user_id"] == lecturer["id"] for r in reversals)
    assert (await balance_of(owner_db, wi), await balance_of(owner_db, w2)) == (2000, 1000)
    assert await balance_of(owner_db, w1) == 850  # the removed member's own investment elsewhere stays
    team_row = await owner_db.fetchrow("SELECT removed_at FROM teams WHERE id = $1", doomed)
    membership = await owner_db.fetchrow("SELECT removed_at FROM team_members WHERE team_id = $1", doomed)
    assert team_row["removed_at"] is not None and membership["removed_at"] is not None
    # Former members keep their wallet (FR13) and can join another team later.
    assert await owner_db.fetchval("SELECT revoked_at FROM wallets WHERE id = $1", w1) is None
    assert event["data"]["team_id"] == str(doomed) and event["data"]["change"] == "team_removed"
    [entry] = await audit_rows(owner_db, campaign, "team.removed")
    assert entry["payload"]["refunded_investments"] == 2 and entry["payload"]["refunded_amount"] == 500

    listed = (await client.get(f"/api/campaigns/{campaign}/teams")).json()["teams"]
    assert [(t["name"], t["funding"]["total"]) for t in listed] == [("Survivor", 150)]
    with_removed = (await client.get(f"/api/campaigns/{campaign}/teams?include_removed=true")).json()["teams"]
    assert {t["name"]: t["removed_at"] is not None for t in with_removed} == {"Doomed": True, "Survivor": False}
    error_of(await client.delete(f"/api/teams/{doomed}"), 404, "NOT_FOUND")  # already gone


# =============================================================================
# Members, join codes and names (lecturer)
# =============================================================================
async def test_lecturer_adds_and_removes_members(client, factory, owner_db):
    _, campaign = await _lecturer_with_campaign(factory, client, status="open")
    team = (await _form(client, campaign, "Alpha", [uni(1), uni(2)])).json()["team"]
    other = (await _form(client, campaign, "Beta", [uni(9)])).json()["team"]
    url = f"/api/teams/{team['id']}/members"
    await owner_db.execute("DELETE FROM email_outbox")

    added = await client.post(url, json={"email": uni(3).upper()})
    assert added.status_code == 201, added.text
    assert [m["email"] for m in added.json()["team"]["members"]] == [uni(1), uni(2), uni(3)]
    assert added.json()["invite"]["created"] is True and "/invite/" in added.json()["invite"]["dev_link"]
    assert [mail.to for mail in await outbox(owner_db)] == [uni(3)]
    error_of(await client.post(url, json={"email": uni(3)}), 409, "ALREADY_MEMBER", "email")
    already = error_of(await client.post(url, json={"email": uni(9)}), 409, "ALREADY_IN_TEAM", "email")
    assert "'Beta'" in already["message"]
    error_of(await client.post(url, json={"email": "friend@gmail.com"}), 422, "NOT_UNIVERSITY_EMAIL", "email")
    error_of(await client.post(url, json={"email": "nope"}), 422, "VALIDATION_ERROR", "email")

    lead_id = team["members"][0]["user_id"]
    removed = await client.delete(f"{url}/{lead_id}")
    assert removed.status_code == 200, removed.text
    members = removed.json()["team"]["members"]
    assert [(m["email"], m["role_in_team"]) for m in members] == [(uni(2), "lead"), (uni(3), "member")]
    [entry] = await audit_rows(owner_db, campaign, "team.member_removed")
    assert entry["payload"]["new_lead"] == members[0]["user_id"]
    error_of(await client.delete(f"{url}/{uuid.uuid4()}"), 404, "NOT_FOUND")

    # The former lead keeps one wallet and can move to the other team.
    moved = await client.post(f"/api/teams/{other['id']}/members", json={"email": uni(1)})
    assert moved.status_code == 201, moved.text
    wallets = await owner_db.fetch("SELECT revoked_at FROM wallets WHERE user_id = $1", uuid.UUID(lead_id))
    assert [w["revoked_at"] for w in wallets] == [None]


async def test_a_student_with_money_in_a_team_cannot_join_it(client, factory, owner_db):
    """A team may not invest in itself (FR14); joining a team you hold a stake in would
    get round that, so the stake must be withdrawn first."""
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding")
    member, newcomer = await factory.user("student"), await factory.user("student")
    team = await factory.team(campaign, lecturer["id"], members=[member["id"]])
    wallet = await factory.wallet(campaign, newcomer["id"], lecturer["id"])  # e.g. left another team earlier
    stake = await invest(owner_db, wallet=wallet, team=team, campaign=campaign, owner=lecturer["id"], amount=100)
    await login(client, lecturer["email"])
    url = f"/api/teams/{team}/members"

    error = error_of(await client.post(url, json={"email": newcomer["email"]}), 409, "INVESTED_IN_TEAM", "email")
    assert "V$100" in error["message"]

    await withdraw(owner_db, stake)
    assert (await client.post(url, json={"email": newcomer["email"]})).status_code == 201


async def test_lecturer_regenerates_join_code_and_renames_team(client, factory, owner_db):
    _, campaign = await _lecturer_with_campaign(factory, client, status="open")
    team = (await _form(client, campaign, "Alpha", [uni(1)])).json()["team"]
    await _form(client, campaign, "Beta", [uni(2)])

    response = await client.post(f"/api/teams/{team['id']}/join-code/regenerate")

    assert response.status_code == 200, response.text
    new_code = response.json()["join_code"]
    assert JOIN_CODE.match(new_code) and new_code != team["join_code"]
    assert await owner_db.fetchval("SELECT join_code FROM teams WHERE id = $1", uuid.UUID(team["id"])) == new_code

    renamed = await client.patch(f"/api/teams/{team['id']}", json={"name": "Alpha Ventures"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Alpha Ventures"
    error_of(await client.patch(f"/api/teams/{team['id']}", json={"name": "beta"}), 409, "TEAM_NAME_TAKEN", "name")
    actions = [e["action"] for e in await audit_rows(owner_db, campaign)]
    assert actions[-2:] == ["team.join_code_regenerated", "team.renamed"]

    student = await factory.user("student")
    await login(client, student["email"])
    error_of(await client.post(f"/api/teams/{team['id']}/join-code/regenerate"), 403, "FORBIDDEN")


# =============================================================================
# The private project room (FR6)
# =============================================================================
async def test_project_room_is_private_to_members_and_the_lecturer(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="open", title="Venture Lab", external_investors_enabled=True)
    s1 = await factory.user("student", name="Amir Hakim")
    s2, s3, s4 = await factory.user("student"), await factory.user("student"), await factory.user("student")
    team = await factory.team(campaign, lecturer["id"], name="Bubble Tea Bros", members=[s1["id"], s2["id"]])
    await factory.team(campaign, lecturer["id"], members=[s3["id"]])
    elsewhere = await factory.campaign(lecturer["id"], status="open")
    await factory.team(elsewhere, lecturer["id"], members=[s4["id"]])
    investor, other_lecturer = await factory.user("investor"), await factory.user("lecturer")
    await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor")
    url = f"/api/teams/{team}/room"

    await login(client, s1["email"])
    response = await client.get(url)
    assert response.status_code == 200, response.text
    room = response.json()
    assert room["name"] == "Bubble Tea Bros" and JOIN_CODE.match(room["join_code"]) and room["viewer_role"] == "student"
    assert [(m["full_name"], m["role_in_team"], m["is_me"]) for m in room["members"]][0] == ("Amir Hakim", "lead", True)
    assert room["campaign"]["title"] == "Venture Lab" and room["campaign"]["status_label"] == "Open"
    assert room["permissions"] == {
        "can_edit_pitch": True, "can_set_low_visibility": True, "can_upload": True, "can_use_coach": True,
        "can_manage_team": False,
    }

    await login(client, lecturer["email"])
    as_lecturer = (await client.get(url)).json()
    assert as_lecturer["permissions"]["can_manage_team"] is True and as_lecturer["permissions"]["can_edit_pitch"] is False
    assert not any(m["is_me"] for m in as_lecturer["members"])

    for outsider, status in ((s3, 403), (s4, 404), (investor, 403), (other_lecturer, 404)):
        await login(client, outsider["email"])
        assert (await client.get(url)).status_code == status, outsider


# =============================================================================
# Pitch card (FR16) and low visibility (FR20): team members only
# =============================================================================
async def test_members_edit_the_one_screen_pitch_card(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="open")
    member, outsider = await factory.user("student"), await factory.user("student")
    team = await factory.team(campaign, lecturer["id"], members=[member["id"]])
    await factory.team(campaign, lecturer["id"], members=[outsider["id"]])
    url = f"/api/teams/{team}/pitch"
    await login(client, member["email"])

    response = await client.patch(url, json={
        "idea": "Bubble tea kiosk on the Block D walkway",
        "summary": "Students queue for drinks between classes; we bring the drinks to them.",
        "highlights": ["Sold 400 cups at the pop-up", "  Supplier secured  ", ""],
    })

    assert response.status_code == 200, response.text
    card = response.json()
    assert card["idea"] == "Bubble tea kiosk on the Block D walkway"
    assert card["highlights"] == ["Sold 400 cups at the pop-up", "Supplier secured"]
    stored = await owner_db.fetchrow("SELECT idea, summary, highlights FROM teams WHERE id = $1", team)
    assert stored["summary"].startswith("Students queue")
    assert json.loads(stored["highlights"]) == ["Sold 400 cups at the pop-up", "Supplier secured"]
    [entry] = await audit_rows(owner_db, campaign, "team.pitch_updated")
    assert entry["payload"]["fields"] == ["highlights", "idea", "summary"] and entry["actor_user_id"] == member["id"]

    for body, field in [
        ({"idea": "x" * 161}, "idea"),
        ({"summary": "x" * 901}, "summary"),
        ({"highlights": ["a", "b", "c", "d"]}, "highlights"),
        ({"highlights": ["x" * 141]}, "highlights"),
        ({"name": "Renamed by a student"}, "name"),  # the team name is the lecturer's to set
    ]:
        error_of(await client.patch(url, json=body), 422, "VALIDATION_ERROR", field)
    partial = await client.patch(url, json={"summary": "x" * 900})  # exactly at the limit; other parts kept
    assert partial.status_code == 200 and partial.json()["idea"] == card["idea"]

    await login(client, outsider["email"])
    error_of(await client.patch(url, json={"idea": "Sabotage"}), 403, "FORBIDDEN")
    await login(client, lecturer["email"])
    error_of(await client.patch(url, json={"idea": "Lecturer edit"}), 403, "FORBIDDEN")
    await factory.advance(campaign, "locked")
    await login(client, member["email"])
    error_of(await client.patch(url, json={"idea": "Too late"}), 409, "INVALID_STATE")


async def test_low_visibility_needs_a_reason_and_is_shown_to_the_lecturer(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding", external_investors_enabled=True)
    member, outsider = await factory.user("student"), await factory.user("student")
    team = await factory.team(campaign, lecturer["id"], members=[member["id"]])
    await factory.team(campaign, lecturer["id"], members=[outsider["id"]])
    url = f"/api/teams/{team}/low-visibility"
    await login(client, member["email"])

    error_of(await client.post(url, json={"enabled": True}), 422, "REASON_REQUIRED", "reason")
    response = await client.post(url, json={"enabled": True, "reason": "Our supplier deal is confidential"})
    assert response.status_code == 200, response.text
    assert response.json() == {"team_id": str(team), "low_visibility": True, "changed": True}
    assert (await client.post(url, json={"enabled": True, "reason": "Again"})).json()["changed"] is False
    [entry] = await audit_rows(owner_db, campaign, "team.low_visibility_changed")
    assert entry["payload"]["reason"] == "Our supplier deal is confidential" and entry["payload"]["enabled"] is True

    await login(client, lecturer["email"])
    rows = (await client.get(f"/api/campaigns/{campaign}/teams")).json()["teams"]
    assert {r["id"]: r["low_visibility"] for r in rows}[str(team)] is True  # the lecturer sees a badge

    await login(client, member["email"])
    turned_off = await client.post(url, json={"enabled": False})
    assert turned_off.json() == {"team_id": str(team), "low_visibility": False, "changed": True}
    await login(client, outsider["email"])
    error_of(await client.post(url, json={"enabled": True, "reason": "Hide them"}), 403, "FORBIDDEN")
    await factory.advance(campaign, "locked")
    await login(client, member["email"])
    error_of(await client.post(url, json={"enabled": True, "reason": "Late"}), 409, "INVALID_STATE")
