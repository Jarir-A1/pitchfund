"""Direct uploads to S3 (decision D10): ticket -> the browser uploads to storage -> complete.

A fake, in-memory S3 stands in for the bucket: the browser's upload is simulated by
putting the bytes at the key of the signed form. The real S3 client is checked separately:
its pre-signed POST must use the regional address and Signature V4."""

from __future__ import annotations

from typing import Any

import pytest

from app.config import settings
from app.core import storage as storage_module
from app.core.errors import AppError
from app.services import submissions as service
from app.worker.runner import run_pending_jobs
from tests.conftest import login
from tests.test_rag_extract import docx_bytes
from tests.test_submissions import PROPOSAL_TEXT, pptx_bytes, team_setup


class FakeS3:
    """The parts of S3Storage the direct-upload flow uses, kept in memory."""

    name = "s3"
    direct_uploads = True

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str | None]] = {}
        self.forms: list[dict[str, Any]] = []

    async def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        self.objects[key] = (data, content_type)

    async def get(self, key: str) -> bytes:
        if key not in self.objects:
            raise AppError("File not found.", code="FILE_NOT_FOUND", status_code=404)
        return self.objects[key][0]

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    async def exists(self, key: str) -> bool:
        return key in self.objects

    async def size(self, key: str) -> int | None:
        return len(self.objects[key][0]) if key in self.objects else None

    async def copy(self, source: str, target: str, content_type: str | None = None) -> None:
        self.objects[target] = (self.objects[source][0], content_type)

    async def presigned_post(self, key: str, *, max_bytes: int, expires_s: int) -> tuple[str, dict[str, str]]:
        self.forms.append({"key": key, "max_bytes": max_bytes, "expires_s": expires_s})
        return "https://pitchfund-test.s3.ap-southeast-1.amazonaws.com/", {"key": key, "policy": "signed"}


@pytest.fixture
def s3() -> Any:
    fake = FakeS3()
    storage_module.reset_storage_for_tests(fake)
    yield fake
    storage_module.reset_storage_for_tests(None)


def proposal_bytes() -> bytes:
    return docx_bytes(PROPOSAL_TEXT)


async def ticket(client: Any, team_id: Any, slot: str = "proposal", name: str = "proposal.docx", size: int = 5000) -> Any:
    return await client.post(f"/api/teams/{team_id}/submission/{slot}/direct-upload", json={"filename": name, "size": size})


async def test_a_proposal_goes_straight_to_storage_and_becomes_the_new_version(client, factory, owner_db, s3):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    data = proposal_bytes()
    response = await ticket(client, t["team_id"], size=len(data))
    assert response.status_code == 200, response.text
    form = response.json()
    assert form["direct"] is True and form["url"].startswith("https://") and form["token"]
    key = form["fields"]["key"]
    assert key.startswith(f"incoming/{t['campaign_id']}/{t['team_id']}/") and key.endswith(".docx")
    assert s3.forms[0]["max_bytes"] == settings.max_upload_mb_proposal * 1024 * 1024  # S3 enforces the limit

    await s3.put(key, data)  # what the browser does with the form
    done = await client.post(
        f"/api/teams/{t['team_id']}/submission/proposal/direct-upload/complete", json={"token": form["token"]}
    )
    assert done.status_code == 200, done.text
    version = done.json()
    assert version["version_no"] == 1 and version["proposal"]["status"] == "processing"
    assert version["proposal"]["filename"] == "proposal.docx"

    row = await owner_db.fetchrow("SELECT proposal_storage_key, proposal_size, proposal_mime FROM submissions")
    assert row["proposal_storage_key"].startswith("submissions/") and row["proposal_size"] == len(data)
    assert key not in s3.objects  # the incoming copy is gone
    assert s3.objects[row["proposal_storage_key"]] == (data, row["proposal_mime"])  # checked type stored

    assert await run_pending_jobs() == 1  # processed exactly like an ordinary upload
    view = (await client.get(f"/api/teams/{t['team_id']}/submission")).json()
    assert view["current"]["proposal"]["status"] == "ready"


async def test_slides_go_straight_to_storage_too(client, factory, s3):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    form = (await ticket(client, t["team_id"], "slides", "Pitch.pptx")).json()
    await s3.put(form["fields"]["key"], pptx_bytes())
    done = await client.post(f"/api/teams/{t['team_id']}/submission/slides/direct-upload/complete", json={"token": form["token"]})
    assert done.status_code == 200, done.text
    assert done.json()["slides"]["filename"] == "Pitch.pptx"


async def test_local_storage_answers_direct_false(client, factory):
    """Laptop and test setups keep files themselves: the page then uses the multipart route."""
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    response = await ticket(client, t["team_id"])
    assert response.status_code == 200 and response.json()["direct"] is False and response.json()["url"] is None


async def test_the_ticket_checks_everything_before_a_byte_is_sent(client, factory, s3):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    too_big = settings.max_upload_mb_slides * 1024 * 1024 + 1
    for slot, name, size, status, code in (
        ("proposal", "notes.txt", 100, 422, "UNSUPPORTED_FILE_TYPE"),
        ("slides", "deck.pptx", too_big, 413, "FILE_TOO_LARGE"),
        ("proposal", "empty.pdf", 0, 422, "FILE_EMPTY"),
    ):
        response = await ticket(client, t["team_id"], slot, name, size)
        assert response.status_code == status and response.json()["error"]["code"] == code, response.text
    assert (await ticket(client, t["team_id"], "video")).status_code == 422  # not a file slot
    await login(client, t["carol"]["email"])  # another team
    assert (await ticket(client, t["team_id"])).status_code == 403
    assert s3.forms == []  # no upload form was ever signed


async def test_a_token_works_only_for_its_own_person_team_and_slot(client, factory, s3):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    form = (await ticket(client, t["team_id"])).json()
    await s3.put(form["fields"]["key"], proposal_bytes())
    wrong_slot = await client.post(f"/api/teams/{t['team_id']}/submission/slides/direct-upload/complete", json={"token": form["token"]})
    assert wrong_slot.status_code == 403
    await login(client, t["bob"]["email"])  # a team-mate, but not the one who asked
    other_person = await client.post(f"/api/teams/{t['team_id']}/submission/proposal/direct-upload/complete", json={"token": form["token"]})
    assert other_person.status_code == 403
    forged = await client.post(
        f"/api/teams/{t['team_id']}/submission/proposal/direct-upload/complete", json={"token": form["token"][:-4] + "abcd"}
    )
    assert forged.status_code == 400 and forged.json()["error"]["code"] == "UPLOAD_INVALID"


async def test_an_expired_token_is_refused(client, factory, s3, monkeypatch):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    form = (await ticket(client, t["team_id"])).json()
    monkeypatch.setattr(service, "DIRECT_TOKEN_MAX_AGE_S", -1)
    response = await client.post(f"/api/teams/{t['team_id']}/submission/proposal/direct-upload/complete", json={"token": form["token"]})
    assert response.status_code == 410 and response.json()["error"]["code"] == "UPLOAD_EXPIRED"


async def test_a_renamed_file_is_refused_and_deleted_from_storage(client, factory, owner_db, s3):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    form = (await ticket(client, t["team_id"], name="proposal.docx")).json()
    key = form["fields"]["key"]
    await s3.put(key, b"MZ\x90\x00 this is a program, not a Word document")
    response = await client.post(f"/api/teams/{t['team_id']}/submission/proposal/direct-upload/complete", json={"token": form["token"]})
    assert response.status_code == 422, response.text
    assert key not in s3.objects and s3.objects == {}
    assert await owner_db.fetchval("SELECT count(*) FROM submissions") == 0


async def test_a_file_that_never_arrived_is_a_clear_error(client, factory, s3):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    form = (await ticket(client, t["team_id"])).json()
    response = await client.post(f"/api/teams/{t['team_id']}/submission/proposal/direct-upload/complete", json={"token": form["token"]})
    assert response.status_code == 409 and response.json()["error"]["code"] == "UPLOAD_MISSING"


async def test_uploads_close_with_the_campaign(client, factory, s3):
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    form = (await ticket(client, t["team_id"])).json()
    await s3.put(form["fields"]["key"], proposal_bytes())
    await factory.advance(t["campaign_id"], "locked")
    response = await client.post(f"/api/teams/{t['team_id']}/submission/proposal/direct-upload/complete", json={"token": form["token"]})
    assert response.status_code == 409


def test_the_real_s3_client_signs_for_the_regional_address(monkeypatch):
    """boto3's default pre-signed POST uses the global address and the old V2 signature,
    which a bucket in ap-southeast-1 answers with a redirect that browsers cannot follow."""
    monkeypatch.setattr(settings, "s3_bucket", "pitchfund-test")
    monkeypatch.setattr(settings, "s3_region", "ap-southeast-1")
    monkeypatch.setattr(settings, "s3_endpoint_url", None)
    monkeypatch.setattr(settings, "s3_access_key_id", "AKIATESTTESTTEST")
    monkeypatch.setattr(settings, "s3_secret_access_key", "test-secret")
    store = storage_module.S3Storage()
    form = store._signer.generate_presigned_post("pitchfund-test", "incoming/a/b/c.pdf", ExpiresIn=60)
    assert form["url"] == "https://pitchfund-test.s3.ap-southeast-1.amazonaws.com/"
    assert form["fields"]["x-amz-algorithm"] == "AWS4-HMAC-SHA256"


def test_minio_gets_a_path_style_form_at_its_public_address(monkeypatch):
    monkeypatch.setattr(settings, "s3_bucket", "pitchfund")
    monkeypatch.setattr(settings, "s3_region", "us-east-1")
    monkeypatch.setattr(settings, "s3_endpoint_url", "http://minio:9000")
    monkeypatch.setattr(settings, "s3_public_endpoint_url", "http://localhost:9000")
    monkeypatch.setattr(settings, "s3_access_key_id", "minio")
    monkeypatch.setattr(settings, "s3_secret_access_key", "minio-secret")
    store = storage_module.S3Storage()
    form = store._signer.generate_presigned_post("pitchfund", "incoming/x.pdf", ExpiresIn=60)
    assert form["url"] == "http://localhost:9000/pitchfund"
