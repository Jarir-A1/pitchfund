"""Module D: browsing pitches, the pitch page and the full proposal (FR16-FR21, IR 3.6.1).

Each test checks one visibility rule from the point of view of the person who must NOT
see something (a student, an external investor) and, where it matters, of the lecturer
who always may. Investments are seeded as the database owner while the campaign is in
funding; the ledger trigger still validates every row."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.conftest import login
from tests.test_campaigns import error_of, seed_submission
from tests.test_ledger_api import World, add_investor, build_world, seed_invest


async def browse(client: Any, world: World, **params: Any) -> dict[str, Any]:
    response = await client.get(f"/api/campaigns/{world.campaign}/pitches", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def cards_by_id(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {card["team_id"]: card for card in body["teams"]}


async def team_code(owner_db: Any, team_id: uuid.UUID) -> str:
    return await owner_db.fetchval("SELECT code FROM teams WHERE id = $1", team_id)


# =============================================================================
# FR17: funding visibility modes
# =============================================================================
async def test_live_mode_shows_totals_to_participants(client, factory, owner_db):
    world = await build_world(factory)
    await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 100)
    await login(client, world.students[2]["email"])
    body = await browse(client, world)
    assert body["totals_visible"] is True and body["funding_note"] == "Funding totals update live."
    assert cards_by_id(body)[str(world.teams[1])]["funding"] == {"total": 100, "backers": 1}
    assert body["campaign_total"] == 100 and body["investments"] == 1


async def test_lecturer_only_mode_hides_totals_from_participants_but_not_the_lecturer(client, factory, owner_db):
    world = await build_world(factory, funding_visibility="lecturer_only")
    await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 100)

    await login(client, world.students[2]["email"])
    body = await browse(client, world)
    assert body["totals_visible"] is False and "keeps funding totals private" in body["funding_note"]
    assert all(card["funding"] is None for card in body["teams"])
    assert body["campaign_total"] is None and body["investments"] is None
    page = (await client.get(f"/api/teams/{world.teams[1]}/pitch")).json()
    assert page["funding"] is None and page["totals_visible"] is False

    await login(client, world.lecturer["email"])
    body = await browse(client, world)
    assert body["totals_visible"] is True and body["participants_see_totals"] is False
    assert cards_by_id(body)[str(world.teams[1])]["funding"] == {"total": 100, "backers": 1}


async def test_revealed_at_close_mode_shows_totals_once_the_campaign_locks(client, factory, owner_db):
    world = await build_world(factory, funding_visibility="revealed_at_close")
    await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 100)
    await login(client, world.students[2]["email"])
    body = await browse(client, world)
    assert body["totals_visible"] is False and body["funding_note"] == "Funding totals are revealed when the campaign closes."

    await factory.advance(world.campaign, "locked")
    body = await browse(client, world)
    assert body["totals_visible"] is True and cards_by_id(body)[str(world.teams[1])]["funding"]["total"] == 100


async def test_hidden_until_threshold_mode_reveals_totals_after_enough_investments(client, factory, owner_db):
    world = await build_world(factory, funding_visibility="hidden_until_threshold", funding_threshold=2)
    await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 100)
    await login(client, world.students[2]["email"])
    body = await browse(client, world)
    assert body["totals_visible"] is False and "after 2 investments" in body["funding_note"]

    await seed_invest(owner_db, world, world.wallets[1], world.teams[0], 50)
    body = await browse(client, world)
    assert body["totals_visible"] is True and body["investments"] == 2 and body["campaign_total"] == 150


# =============================================================================
# FR19: anonymised display
# =============================================================================
async def test_anonymised_display_hides_other_teams_names_and_members(client, factory, owner_db):
    world = await build_world(factory, anonymised_display=True)
    bravo_code = await team_code(owner_db, world.teams[1])
    await login(client, world.students[0]["email"])

    cards = cards_by_id(await browse(client, world))
    assert cards[str(world.teams[0])]["display_name"] == "Alpha" and cards[str(world.teams[0])]["anonymised"] is False
    assert cards[str(world.teams[1])]["display_name"] == f"Team {bravo_code}" and cards[str(world.teams[1])]["anonymised"]
    # Search covers only what the viewer can see: the hidden real name must not match.
    assert (await browse(client, world, q="Bravo"))["teams"] == []
    assert [c["team_id"] for c in (await browse(client, world, q=bravo_code))["teams"]] == [str(world.teams[1])]

    page = (await client.get(f"/api/teams/{world.teams[1]}/pitch")).json()
    assert page["display_name"] == f"Team {bravo_code}" and page["members"] is None
    own = (await client.get(f"/api/teams/{world.teams[0]}/pitch")).json()
    assert [m["name"] for m in own["members"]] == ["Alpha Lead"]

    await login(client, world.lecturer["email"])
    page = (await client.get(f"/api/teams/{world.teams[1]}/pitch")).json()
    assert page["display_name"] == "Bravo" and page["members"][0]["name"] == "Bravo Lead"


# =============================================================================
# FR20: low-visibility teams and external investors
# =============================================================================
async def test_low_visibility_teams_are_invisible_to_investors_only(client, factory, owner_db):
    world = await build_world(factory, status="open", external_investors_enabled=True)
    charlie = world.teams[2]
    await seed_submission(owner_db, charlie, world.campaign, world.owner)
    await owner_db.execute("UPDATE teams SET low_visibility = true WHERE id = $1", charlie)
    await factory.advance(world.campaign, "funding")
    investor, _ = await add_investor(factory, world)

    await login(client, investor["email"])
    body = await browse(client, world)
    assert str(charlie) not in cards_by_id(body) and body["total_teams"] == 2
    missing = error_of(await client.get(f"/api/teams/{uuid.uuid4()}/pitch"), 404, "NOT_FOUND")
    hidden = error_of(await client.get(f"/api/teams/{charlie}/pitch"), 404, "NOT_FOUND")
    assert hidden["message"] == missing["message"]  # existence must not leak
    error_of(await client.get(f"/api/teams/{charlie}/proposal"), 404, "NOT_FOUND")
    # External investors never receive students' university emails (NFR11).
    page = (await client.get(f"/api/teams/{world.teams[0]}/pitch")).json()
    assert page["members"][0]["email"] is None and page["low_visibility"] is None

    await login(client, world.students[0]["email"])
    cards = cards_by_id(await browse(client, world))
    assert cards[str(charlie)]["low_visibility"] is None  # only the team itself and the lecturer see the flag
    assert (await client.get(f"/api/teams/{charlie}/proposal")).status_code == 200

    await login(client, world.students[2]["email"])
    assert cards_by_id(await browse(client, world))[str(charlie)]["low_visibility"] is True


# =============================================================================
# FR21: no leaderboard while the campaign runs
# =============================================================================
async def test_participants_get_no_funding_sorts_while_the_campaign_runs(client, factory, owner_db):
    world = await build_world(factory)
    await login(client, world.students[0]["email"])
    body = await browse(client, world, sort="most_funded")
    assert [o["key"] for o in body["sort_options"]] == ["shuffled", "name", "not_backed_first"]
    assert body["sort"] == "shuffled" and "no funding leaderboard" in body["sort_note"]
    assert [c["display_name"] for c in (await browse(client, world, sort="name"))["teams"]] == ["Alpha", "Bravo", "Charlie"]

    await login(client, world.lecturer["email"])
    body = await browse(client, world, sort="most_funded")
    assert body["sort"] == "most_funded" and "most_funded" in [o["key"] for o in body["sort_options"]]


async def test_funding_sorts_open_after_publication_only_when_totals_are_visible(client, factory, owner_db):
    world = await build_world(factory)
    await seed_invest(owner_db, world, world.wallets[0], world.teams[2], 300)
    await seed_invest(owner_db, world, world.wallets[2], world.teams[1], 100)
    await factory.advance(world.campaign, "published")
    await login(client, world.students[1]["email"])
    body = await browse(client, world, sort="most_funded")
    assert body["sort"] == "most_funded" and body["sort_note"] is None
    assert [c["display_name"] for c in body["teams"]] == ["Charlie", "Bravo", "Alpha"]

    await owner_db.execute("UPDATE campaigns SET funding_visibility = 'lecturer_only' WHERE id = $1", world.campaign)
    body = await browse(client, world, sort="most_funded")
    # The ORDER of the cards alone would leak the hidden ranking (FR17), so no funding sort.
    assert body["sort"] == "shuffled" and body["sort_note"].startswith("Funding totals are hidden")
    assert "most_funded" not in [o["key"] for o in body["sort_options"]]


# =============================================================================
# The viewer's own position
# =============================================================================
async def test_cards_and_pitch_page_show_my_investment_cap_and_whether_i_can_invest(client, factory, owner_db):
    world = await build_world(factory)  # cap V$500, opening V$1,000
    await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 500)
    await seed_invest(owner_db, world, world.wallets[0], world.teams[2], 100)
    await login(client, world.students[0]["email"])

    body = await browse(client, world)
    cards = cards_by_id(body)
    assert (cards[str(world.teams[1])]["my_investment"], cards[str(world.teams[1])]["at_cap"]) == (500, True)
    assert (cards[str(world.teams[2])]["cap_left"], cards[str(world.teams[2])]["at_cap"]) == (400, False)
    assert cards[str(world.teams[0])]["is_mine"] is True
    assert body["wallet"]["balance"] == 400 and body["can_invest"] is True
    assert {c["display_name"] for c in (await browse(client, world, filter="backed"))["teams"]} == {"Bravo", "Charlie"}
    assert (await browse(client, world, filter="not_backed"))["teams"] == []  # own team is never "not backed"

    async def position(team: uuid.UUID) -> dict[str, Any]:
        return (await client.get(f"/api/teams/{team}/pitch")).json()["position"]

    assert (await position(world.teams[1]))["reason_code"] == "CAP_REACHED"
    open_position = await position(world.teams[2])
    assert open_position["can_invest"] is True and open_position["max_investable"] == 400
    assert (await position(world.teams[0]))["reason_code"] == "SELF_INVESTMENT"

    await factory.advance(world.campaign, "locked")
    assert (await position(world.teams[2]))["reason_code"] == "FUNDING_CLOSED"


# =============================================================================
# FR16: the full proposal behind the card
# =============================================================================
async def test_other_teams_proposals_open_with_the_funding_window(client, factory, owner_db):
    world = await build_world(factory, status="open")
    await seed_submission(owner_db, world.teams[1], world.campaign, world.owner, video=True)
    await login(client, world.students[0]["email"])
    error_of(await client.get(f"/api/teams/{world.teams[1]}/proposal"), 409, "PROPOSAL_NOT_YET_VISIBLE")

    await login(client, world.students[1]["email"])
    own = await client.get(f"/api/teams/{world.teams[1]}/proposal")
    assert own.status_code == 200 and own.json()["version_no"] == 1 and own.json()["word_count"] == 8

    await factory.advance(world.campaign, "funding")
    await login(client, world.students[0]["email"])
    assert (await client.get(f"/api/teams/{world.teams[1]}/proposal")).status_code == 200
    error_of(await client.get(f"/api/teams/{world.teams[2]}/proposal"), 404, "PROPOSAL_NOT_AVAILABLE")
    page = (await client.get(f"/api/teams/{world.teams[1]}/pitch")).json()
    assert page["proposal_available"] is True and page["video_provider"] == "youtube"
    assert page["embed_url"] == "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ"


@pytest.mark.parametrize("path", ["/api/campaigns/{campaign}/pitches", "/api/teams/{team}/pitch", "/api/teams/{team}/proposal"])
async def test_people_outside_the_campaign_cannot_open_pitches(client, factory, owner_db, path):
    world = await build_world(factory, teams=1)
    outsider = await factory.user("student")
    await login(client, outsider["email"])
    error_of(await client.get(path.format(campaign=world.campaign, team=world.teams[0])), 404, "NOT_FOUND")


# =============================================================================
# FR18: named backers
# =============================================================================
async def test_named_backers_follow_the_backer_visibility_setting(client, factory, owner_db):
    world = await build_world(factory, backer_visibility="team")
    bravo = world.teams[1]
    await seed_invest(owner_db, world, world.wallets[0], bravo, 100)

    async def backers_seen_by(email: str) -> tuple[bool, Any]:
        await login(client, email)
        page = (await client.get(f"/api/teams/{bravo}/pitch")).json()
        return page["backers_visible"], page["backers"]

    visible, backers = await backers_seen_by(world.students[1]["email"])  # Bravo's own member
    assert visible is True and [(b["name"], b["kind"], b["amount"]) for b in backers] == [("Alpha Lead", "student", 100)]
    assert await backers_seen_by(world.students[2]["email"]) == (False, None)  # another team's member

    await owner_db.execute("UPDATE campaigns SET backer_visibility = 'everyone' WHERE id = $1", world.campaign)
    assert (await backers_seen_by(world.students[2]["email"]))[0] is True
    await owner_db.execute("UPDATE campaigns SET backer_visibility = 'lecturer_only' WHERE id = $1", world.campaign)
    assert await backers_seen_by(world.students[1]["email"]) == (False, None)
    assert (await backers_seen_by(world.lecturer["email"]))[0] is True


# =============================================================================
# Pure helpers: video links and card previews
# =============================================================================
@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1m30s", ("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?start=90", "youtube")),
        ("https://youtube.com/shorts/dQw4w9WgXcQ", ("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ", "youtube")),
        ("https://vimeo.com/76979871", ("https://player.vimeo.com/video/76979871?dnt=1", "vimeo")),
        ("javascript:alert(1)", (None, None)),
        ("https://example.com/video.mp4", (None, None)),
    ],
)
def test_video_embed_accepts_only_known_safe_players(url, expected):
    from app.services.pitches import video_embed

    assert video_embed(url) == expected


def test_summary_preview_cuts_at_a_word_boundary():
    from app.services.pitches import summary_preview

    text, truncated = summary_preview("word " * 100, limit=50)
    assert truncated and len(text) <= 50 and text.endswith("word…")
    assert summary_preview("  short   text ") == ("short text", False)
