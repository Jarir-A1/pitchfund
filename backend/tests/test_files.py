"""Module F: downloading stored originals, with per-file authorisation (FR6, FR8, FR20)."""

from __future__ import annotations

from tests.conftest import login
from tests.test_campaigns import error_of
from tests.test_rubric_api import RUBRIC, upload
from tests.test_submissions import proposal_file, team_setup


async def test_rubric_file_is_an_attachment_for_the_lecturer_and_in_force_for_students(client, factory):
    t = await team_setup(factory)
    url = f"/api/campaigns/{t['campaign_id']}"
    await login(client, t["lecturer"]["email"])
    rubric = (await upload(client, url)).json()["rubric"]
    response = await client.get(rubric["download_url"])
    assert response.status_code == 200 and response.content == RUBRIC
    assert response.headers["content-disposition"].startswith('attachment; filename="rubric.md"')
    assert response.headers["x-content-type-options"] == "nosniff"

    await login(client, t["alice"]["email"])
    error_of(await client.get(rubric["download_url"]), 403, "FORBIDDEN")  # not confirmed yet
    await login(client, t["lecturer"]["email"])
    await client.post(f"{url}/rubric/confirm")
    await login(client, t["alice"]["email"])
    assert (await client.get(rubric["download_url"])).status_code == 200

    stranger = await factory.user("lecturer")
    await login(client, stranger["email"])
    error_of(await client.get(rubric["download_url"]), 404, "NOT_FOUND")  # other tenant: invisible (NFR1)


async def test_submission_files_current_for_participants_history_for_members(client, factory, owner_db):
    t = await team_setup(factory, status="funding", external_investors_enabled=True)
    investor = await factory.user("investor")
    await factory.wallet(t["campaign_id"], investor["id"], t["lecturer"]["id"], kind="investor", opening=2000)
    await login(client, t["alice"]["email"])
    base = f"/api/teams/{t['team_id']}/submission"
    first = (await client.post(f"{base}/proposal", files=proposal_file())).json()
    second = (await client.post(f"{base}/proposal", files=proposal_file("v2.docx"))).json()
    old_url, current_url = first["proposal"]["download_url"], second["proposal"]["download_url"]
    assert (await client.get(old_url)).status_code == 200  # members see their whole history
    error_of(await client.get(f"/api/files/submission/{second['id']}/slides"), 404, "NOT_FOUND")  # no slides
    error_of(await client.get(f"/api/files/submission/{second['id']}/video"), 422, "VALIDATION_ERROR")

    await login(client, t["carol"]["email"])  # another team's student
    response = await client.get(current_url)
    assert response.status_code == 200 and response.content.startswith(b"PK")
    error_of(await client.get(old_url), 403, "FORBIDDEN")

    await login(client, investor["email"])
    assert (await client.get(current_url)).status_code == 200
    await owner_db.execute("UPDATE teams SET low_visibility = true WHERE id = $1", t["team_id"])
    error_of(await client.get(current_url), 403, "FORBIDDEN")  # FR20: hidden from external investors


async def test_brief_file_download(client, factory):
    t = await team_setup(factory)
    url = f"/api/campaigns/{t['campaign_id']}"
    await login(client, t["lecturer"]["email"])
    brief = (await client.post(f"{url}/brief", files={"file": ("brief.txt", b"Brief text for students.", "text/plain")})).json()
    download = brief["brief"]["download_url"]
    await login(client, t["bob"]["email"])
    response = await client.get(download)
    assert response.status_code == 200 and response.content == b"Brief text for students."
