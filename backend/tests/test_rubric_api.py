"""Module F: rubric upload -> review -> confirm (FR4), and the assignment brief."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.conftest import login
from tests.test_campaigns import audit_rows, error_of

RUBRIC = (Path(__file__).parent / "fixtures" / "rag" / "rubric.md").read_bytes()
BRIEF = b"# Venture pitch brief\n\nWrite a proposal for a student venture.\n\n## Deliverables\n\nA 1,500-word proposal and slides.\n\n## Deadline\n\nWeek 12."


async def setup(factory: Any, status: str = "draft") -> dict[str, Any]:
    lecturer = await factory.user("lecturer")
    student = await factory.user("student")
    campaign_id = await factory.campaign(lecturer["id"], status=status)
    await factory.team(campaign_id, lecturer["id"], members=[student["id"]])
    return {"lecturer": lecturer, "student": student, "campaign_id": campaign_id, "url": f"/api/campaigns/{campaign_id}"}


async def upload(client: Any, url: str, data: bytes = RUBRIC, name: str = "rubric.md") -> Any:
    return await client.post(f"{url}/rubric", files={"file": (name, data, "text/markdown")})


async def test_lecturer_uploads_edits_and_confirms_the_rubric(client, factory, owner_db):
    t = await setup(factory)
    await login(client, t["lecturer"]["email"])
    parsed = (await upload(client, t["url"])).json()["rubric"]
    assert parsed["status"] == "parsed" and parsed["version_no"] == 1 and parsed["download_url"]
    assert [c["code"] for c in parsed["criteria"]] == ["C1", "C2", "C3", "C4"]
    assert parsed["quality_report"]["ok"] is True and parsed["source_text"]

    edited = [
        {"code": c["code"], "title": c["title"], "descriptor": c["descriptor"], "max_score": c["max_score"], "levels": c["levels"]}
        for c in parsed["criteria"]
    ]
    edited[0]["title"], edited[0]["max_score"] = "Market and customers", 40  # weights left blank -> by marks
    response = await client.put(f"{t['url']}/rubric/criteria", json={"criteria": edited})
    assert response.status_code == 200, response.text
    criteria = response.json()["rubric"]["criteria"]
    assert criteria[0]["title"] == "Market and customers" and round(sum(c["weight"] for c in criteria), 4) == 1
    assert response.json()["rubric"]["parse_method"] == "manual"

    confirmed = (await client.post(f"{t['url']}/rubric/confirm")).json()["rubric"]
    canonical = confirmed["canonical_text"]
    assert confirmed["status"] == "confirmed" and canonical.startswith("C1 - Market and customers (max 40 points")
    for c in confirmed["criteria"]:
        assert canonical[c["char_start"] : c["char_end"]] == c["descriptor"]
    chunks = await owner_db.fetch("SELECT criterion_id FROM document_chunks WHERE source_type = 'rubric'")
    assert {str(r["criterion_id"]) for r in chunks} == {c["id"] for c in confirmed["criteria"]}
    actions = [a["action"] for a in await audit_rows(owner_db, t["campaign_id"])]
    assert actions == ["rubric.uploaded", "rubric.criteria_edited", "rubric.confirmed"]


async def test_participants_only_see_the_confirmed_criteria(client, factory):
    t = await setup(factory, status="open")
    await login(client, t["lecturer"]["email"])
    await upload(client, t["url"])
    await login(client, t["student"]["email"])
    assert (await client.get(f"{t['url']}/rubric")).json()["rubric"] is None  # a draft is not "in force"
    await login(client, t["lecturer"]["email"])
    await client.post(f"{t['url']}/rubric/confirm")
    await upload(client, t["url"])  # a newer draft does not hide the confirmed version
    await login(client, t["student"]["email"])
    rubric = (await client.get(f"{t['url']}/rubric")).json()["rubric"]
    assert rubric["status"] == "confirmed" and rubric["version_no"] == 1 and len(rubric["criteria"]) == 4
    assert rubric["quality_report"] is None and rubric["source_text"] is None


async def test_rubric_changes_are_refused_once_funding_starts(client, factory):
    t = await setup(factory, status="funding")
    await login(client, t["lecturer"]["email"])
    error_of(await upload(client, t["url"]), 409, "INVALID_STATE")
    error_of(await client.post(f"{t['url']}/rubric/confirm"), 409, "INVALID_STATE")


async def test_only_the_owning_lecturer_manages_the_rubric(client, factory):
    t = await setup(factory)
    await login(client, t["student"]["email"])
    error_of(await upload(client, t["url"]), 403, "FORBIDDEN")
    other = await factory.user("lecturer")
    await login(client, other["email"])
    error_of(await upload(client, t["url"]), 404, "NOT_FOUND")
    error_of(await client.get(f"{t['url']}/rubric"), 404, "NOT_FOUND")


async def test_criteria_are_validated_and_frozen_after_confirmation(client, factory):
    t = await setup(factory)
    await login(client, t["lecturer"]["email"])
    error_of(await upload(client, t["url"], b"nothing", "rubric.exe"), 422, "UNSUPPORTED_FILE_TYPE", "file")
    await upload(client, t["url"])
    item = {"code": "C1", "title": "A", "descriptor": "Something to mark here.", "max_score": 10}
    error_of(await client.put(f"{t['url']}/rubric/criteria", json={"criteria": [item, item]}), 422, "VALIDATION_ERROR")
    half = {"criteria": [{**item, "weight": 0.5}]}
    assert (await client.put(f"{t['url']}/rubric/criteria", json=half)).status_code == 200
    error_of(await client.post(f"{t['url']}/rubric/confirm"), 422, "VALIDATION_ERROR")  # weights total 50%
    await client.put(f"{t['url']}/rubric/criteria", json={"criteria": [{**item, "weight": 1}]})
    assert (await client.post(f"{t['url']}/rubric/confirm")).status_code == 200
    error_of(await client.put(f"{t['url']}/rubric/criteria", json=half), 409, "RUBRIC_CONFIRMED")


async def test_reparse_uses_the_built_in_parser_when_ai_is_offline(client, factory, owner_db):
    t = await setup(factory)
    await login(client, t["lecturer"]["email"])
    error_of(await client.post(f"{t['url']}/rubric/reparse"), 404, "NO_RUBRIC")
    await upload(client, t["url"])
    response = await client.post(f"{t['url']}/rubric/reparse")
    assert response.status_code == 200, response.text
    assert response.json()["rubric"]["parse_method"] == "heuristic" and len(response.json()["rubric"]["criteria"]) == 4
    assert await audit_rows(owner_db, t["campaign_id"], "rubric.reparsed")


async def test_brief_upload_sections_and_reading(client, factory, owner_db):
    t = await setup(factory, status="open")
    await login(client, t["lecturer"]["email"])
    response = await client.post(f"{t['url']}/brief", files={"file": ("brief.md", BRIEF, "text/markdown")})
    assert response.status_code == 200, response.text
    brief = response.json()["brief"]
    assert brief["version_no"] == 1 and [s["heading"] for s in brief["sections"]][-2:] == ["Deliverables", "Deadline"]
    for section in brief["sections"]:
        assert brief["text"][section["char_start"] : section["char_end"]].strip()
    assert await owner_db.fetchval("SELECT count(*) FROM document_chunks WHERE source_type = 'brief'") > 0
    assert await audit_rows(owner_db, t["campaign_id"], "brief.uploaded")
    await login(client, t["student"]["email"])
    view = (await client.get(f"{t['url']}/brief")).json()
    assert view["brief"]["text"].startswith("# Venture pitch brief") and view["can_edit"] is False
    error_of(await client.post(f"{t['url']}/brief", files={"file": ("b.md", BRIEF, "text/markdown")}), 403, "FORBIDDEN")


async def test_brief_cannot_change_after_submissions_close(client, factory):
    t = await setup(factory, status="locked")
    await login(client, t["lecturer"]["email"])
    error_of(await client.post(f"{t['url']}/brief", files={"file": ("b.md", BRIEF, "text/markdown")}), 409, "INVALID_STATE")
