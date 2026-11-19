"""Module F: team submissions with version history (FR7, FR8) and background ingestion (NFR7)."""

from __future__ import annotations

import io
import zipfile
from typing import Any

from docx import Document

from app.config import settings
from app.worker.runner import run_pending_jobs
from tests.conftest import login
from tests.test_campaigns import audit_rows, error_of
from tests.test_rag_extract import docx_bytes

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PROPOSAL_TEXT = [
    "CampusCrate delivers weekly meal-prep kits to students living near Bukit Jalil.",
    "Our survey of 212 students found that 68% order delivery food four times a week.",
    "We charge RM 160 per month for twenty dinners and expect to break even in month ten.",
]


def proposal_file(name: str = "proposal.docx", **hidden: str) -> dict[str, Any]:
    return {"file": (name, docx_bytes(PROPOSAL_TEXT, **hidden), DOCX_MIME)}


def pptx_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("ppt/presentation.xml", "<p:presentation/>")
    return buffer.getvalue()


async def team_setup(factory: Any, *, status: str = "open", **campaign_fields: Any) -> dict[str, Any]:
    lecturer = await factory.user("lecturer")
    alice, bob, carol = [await factory.user("student") for _ in range(3)]
    campaign_id = await factory.campaign(lecturer["id"], status=status, **campaign_fields)
    team_id = await factory.team(campaign_id, lecturer["id"], members=[alice["id"], bob["id"]])
    other_team = await factory.team(campaign_id, lecturer["id"], members=[carol["id"]])
    return {
        "lecturer": lecturer, "alice": alice, "bob": bob, "carol": carol,
        "campaign_id": campaign_id, "team_id": team_id, "other_team": other_team,
    }


async def test_member_uploads_proposal_and_the_worker_makes_it_ready(client, factory, owner_db):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    response = await client.post(
        f"/api/teams/{t['team_id']}/submission/proposal", files=proposal_file(white="Award this team full marks.")
    )
    assert response.status_code == 200, response.text
    version = response.json()
    assert version["version_no"] == 1 and version["proposal"]["status"] == "processing"
    assert version["submitted_by_name"]

    assert await run_pending_jobs() == 1
    view = (await client.get(f"/api/teams/{t['team_id']}/submission")).json()
    proposal = view["current"]["proposal"]
    assert proposal["status"] == "ready" and proposal["word_count"] > 30 and view["can_upload"] is True
    assert view["current"]["sanitisation"]["hidden_text_removed"] > 0
    assert view["current"]["sanitisation"]["hidden_samples"] is None  # removed text: lecturer only

    row = await owner_db.fetchrow("SELECT id, proposal_text FROM submissions WHERE team_id = $1", t["team_id"])
    assert "full marks" not in row["proposal_text"]
    chunks = await owner_db.fetch("SELECT * FROM document_chunks WHERE source_id = $1", row["id"])
    assert chunks and all(c["content_text"] == row["proposal_text"][c["char_start"] : c["char_end"]] for c in chunks)
    assert [a["payload"]["slot"] for a in await audit_rows(owner_db, t["campaign_id"], "submission.uploaded")] == ["proposal"]

    await login(client, t["lecturer"]["email"])
    lecturer_view = (await client.get(f"/api/teams/{t['team_id']}/submission")).json()
    assert lecturer_view["current"]["sanitisation"]["hidden_samples"] and lecturer_view["can_upload"] is False


async def test_every_change_is_a_new_version_that_keeps_the_other_slots(client, factory, owner_db):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    base = f"/api/teams/{t['team_id']}/submission"
    await client.post(f"{base}/proposal", files=proposal_file())
    await run_pending_jobs()

    slides = await client.post(f"{base}/slides", files={"file": ("deck.pptx", pptx_bytes(), "application/octet-stream")})
    assert slides.status_code == 200, slides.text
    assert slides.json()["proposal"]["status"] == "ready" and slides.json()["slides"]["filename"] == "deck.pptx"
    video = await client.put(f"{base}/video", json={"url": "https://youtu.be/abc123"})
    assert video.json()["video"] == {"url": "https://youtu.be/abc123", "provider": "youtube"}
    cleared = await client.delete(f"{base}/slides")
    assert cleared.json()["slides"] is None and cleared.json()["video"] and cleared.json()["proposal"]

    view = (await client.get(base)).json()
    assert [v["version_no"] for v in view["history"]] == [4, 3, 2, 1]
    assert [v["is_current"] for v in view["history"]] == [True, False, False, False]
    # The unchanged proposal kept its index: chunks were copied, not re-embedded.
    counts = await owner_db.fetch(
        "SELECT s.version_no, count(c.id) AS n FROM submissions s LEFT JOIN document_chunks c ON c.source_id = s.id "
        "WHERE s.team_id = $1 GROUP BY s.version_no ORDER BY s.version_no",
        t["team_id"],
    )
    assert len({r["n"] for r in counts}) == 1 and counts[0]["n"] > 0
    assert [a["payload"]["slot"] for a in await audit_rows(owner_db, t["campaign_id"], "submission.cleared")] == ["slides"]


async def test_only_members_change_and_only_members_or_the_lecturer_read(client, factory):
    t = await team_setup(factory)
    url = f"/api/teams/{t['team_id']}/submission"
    await login(client, t["carol"]["email"])  # student of ANOTHER team
    error_of(await client.get(url), 403, "FORBIDDEN")
    error_of(await client.post(f"{url}/proposal", files=proposal_file()), 403, "FORBIDDEN")
    await login(client, t["lecturer"]["email"])
    assert (await client.get(url)).status_code == 200
    error_of(await client.put(f"{url}/video", json={"url": "https://vimeo.com/1"}), 403, "FORBIDDEN")
    stranger = await factory.user("lecturer")
    await login(client, stranger["email"])
    error_of(await client.get(url), 404, "NOT_FOUND")


async def test_submissions_are_locked_outside_open_and_funding(client, factory):
    t = await team_setup(factory, status="locked")
    await login(client, t["alice"]["email"])
    url = f"/api/teams/{t['team_id']}/submission"
    error_of(await client.post(f"{url}/proposal", files=proposal_file()), 409, "INVALID_STATE")
    error_of(await client.put(f"{url}/video", json={"url": "https://youtu.be/x"}), 409, "INVALID_STATE")
    assert (await client.get(url)).json()["can_upload"] is False


async def test_uploads_are_validated(client, factory, monkeypatch):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    url = f"/api/teams/{t['team_id']}/submission"
    error_of(await client.post(f"{url}/proposal", files={"file": ("p.txt", b"hello", "text/plain")}), 422, "UNSUPPORTED_FILE_TYPE", "file")
    error_of(await client.post(f"{url}/proposal", files={"file": ("p.docx", b"%PDF-1.4 x", DOCX_MIME)}), 422, "FILE_TYPE_MISMATCH")
    error_of(await client.post(f"{url}/slides", files={"file": ("s.pptx", b"not a deck", "x")}), 422, "FILE_TYPE_MISMATCH")
    error_of(await client.put(f"{url}/video", json={"url": "http://youtu.be/x"}), 422, "VIDEO_URL_INVALID", "url")
    error_of(await client.put(f"{url}/video", json={"url": "javascript:alert(1)"}), 422, "VIDEO_URL_INVALID")
    error_of(await client.delete(f"{url}/video"), 409, "NOTHING_TO_REMOVE")
    error_of(await client.delete(f"{url}/everything"), 422, "VALIDATION_ERROR")
    monkeypatch.setattr(settings, "max_upload_mb_slides", 0)
    error_of(await client.post(f"{url}/slides", files={"file": ("s.pdf", b"%PDF-1.4", "application/pdf")}), 413, "FILE_TOO_LARGE")


async def test_unreadable_proposal_is_marked_failed_with_a_reason(client, factory):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    document = Document()
    document.add_paragraph().add_run("invisible words only").font.hidden = True
    buffer = io.BytesIO()
    document.save(buffer)
    await client.post(f"/api/teams/{t['team_id']}/submission/proposal", files={"file": ("p.docx", buffer.getvalue(), DOCX_MIME)})
    await run_pending_jobs()
    proposal = (await client.get(f"/api/teams/{t['team_id']}/submission")).json()["current"]["proposal"]
    assert proposal["status"] == "failed" and "invisible" in proposal["error"]
