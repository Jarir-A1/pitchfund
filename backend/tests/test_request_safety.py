"""S2: another team's proposal FILE follows the same rule as its text (funding window).
S7: a production server refuses unsafe settings and hides the API documentation.
B7: odd header bytes and request ids cannot break a request or the logs."""

from __future__ import annotations

import logging

import httpx
import pytest
from asgiref.wsgi import WsgiToAsgi

from app import create_app
from app.config import settings
from app.core.startup import (
    UnsafeProductionSettings,
    api_docs_enabled,
    check_production_settings,
    startup_problems,
)
from app.services import bootstrap
from app.web import app as web_app
from tests.conftest import login
from tests.test_campaigns import error_of
from tests.test_submissions import pptx_bytes, proposal_file, team_setup

STRONG_KEY = "4f1c9e2b7a6d3c8e0f5a1b2c3d4e5f60718293a4b5c6d7e8"


# =============================================================================
# S2: proposal files before the funding window
# =============================================================================
async def test_other_teams_proposal_files_open_with_the_funding_window(client, factory):
    t = await team_setup(factory, status="open")
    base = f"/api/teams/{t['team_id']}/submission"
    await login(client, t["alice"]["email"])
    version = (await client.post(f"{base}/proposal", files=proposal_file())).json()
    proposal_url = version["proposal"]["download_url"]
    assert (await client.get(proposal_url)).status_code == 200  # own team: always

    await login(client, t["carol"]["email"])  # another team, campaign still open
    error_of(await client.get(proposal_url), 409, "PROPOSAL_NOT_YET_VISIBLE")
    page = (await client.get(f"/api/teams/{t['team_id']}/pitch")).json()
    assert page["submission_id"] is None and page["proposal_available"] is False  # nothing to download yet

    await login(client, t["alice"]["email"])
    slides = await client.post(f"{base}/slides", files={"file": ("deck.pptx", pptx_bytes(), "application/octet-stream")})
    assert slides.status_code == 200, slides.text
    await login(client, t["carol"]["email"])
    page = (await client.get(f"/api/teams/{t['team_id']}/pitch")).json()
    assert page["slides_available"] is True and page["submission_id"] == slides.json()["id"]
    assert (await client.get(f"/api/files/submission/{page['submission_id']}/slides")).status_code == 200
    error_of(await client.get(f"/api/files/submission/{page['submission_id']}/proposal"), 409, "PROPOSAL_NOT_YET_VISIBLE")

    await factory.advance(t["campaign_id"], "funding")
    assert (await client.get(f"/api/files/submission/{page['submission_id']}/proposal")).status_code == 200
    await login(client, t["lecturer"]["email"])
    assert (await client.get(proposal_url)).status_code == 200  # the lecturer reads every version


# =============================================================================
# S7: production start-up checks and API documentation
# =============================================================================
def _production(**changes):
    values = {"environment": "production", "secret_key": STRONG_KEY, "cookie_secure": True,
              "allowed_origins": ["https://pitchfund.example.edu"], **changes}
    return settings.model_copy(update=values)


@pytest.mark.parametrize(
    ("changes", "needle"),
    [
        ({"secret_key": "dev-only-change-me-0f6c3e9a1b7d4c2e8a5f"}, "SECRET_KEY"),
        ({"secret_key": "short-but-random-7Hq"}, "SECRET_KEY"),
        ({"allowed_origins": ["*"]}, "ALLOWED_ORIGINS"),
        ({"allowed_origins": ["https://pitchfund.example.edu", "https://*.example.edu"]}, "ALLOWED_ORIGINS"),
    ],
)
def test_production_refuses_to_start_with_unsafe_settings(changes, needle, caplog):
    config = _production(**changes)
    with caplog.at_level(logging.WARNING, logger="pitchfund.startup"), pytest.raises(UnsafeProductionSettings) as refused:
        check_production_settings(config)
    assert any(needle in problem for problem in refused.value.problems)
    assert "Refusing to start" in caplog.text and needle in caplog.text


def test_cookie_secure_off_is_only_a_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="pitchfund.startup"):
        warnings = check_production_settings(_production(cookie_secure=False))
    assert len(warnings) == 1 and "COOKIE_SECURE" in warnings[0] and "COOKIE_SECURE" in caplog.text
    assert check_production_settings(_production()) == []
    # Outside production nothing is checked: the laptop defaults must keep working.
    assert startup_problems(settings.model_copy(update={"environment": "development", "allowed_origins": ["*"]})) == []


def _quiet_start(monkeypatch):
    """create_app() outside the test environment, without touching the run's logging or
    creating an administrator."""
    monkeypatch.setattr(web_app, "setup_logging", lambda: None)

    async def no_admin() -> None:
        return None

    monkeypatch.setattr(bootstrap, "ensure_bootstrap_admin", no_admin)


def test_the_app_refuses_to_start_in_production_with_a_placeholder_key(monkeypatch):
    _quiet_start(monkeypatch)
    monkeypatch.setattr(settings, "environment", "production")  # the test SECRET_KEY is the placeholder
    with pytest.raises(UnsafeProductionSettings):
        create_app()


def test_api_docs_follow_the_setting():
    assert api_docs_enabled(_production()) is False
    assert api_docs_enabled(_production(api_docs_enabled=True)) is True
    assert api_docs_enabled(settings.model_copy(update={"environment": "development"})) is True


async def test_production_app_serves_no_api_docs(monkeypatch):
    _quiet_start(monkeypatch)
    for name, value in (("environment", "production"), ("secret_key", STRONG_KEY), ("cookie_secure", True),
                        ("allowed_origins", ["https://pitchfund.example.edu"])):
        monkeypatch.setattr(settings, name, value)
    hidden = create_app()
    monkeypatch.setattr(settings, "api_docs_enabled", True)
    shown = create_app()
    for app, expected in ((hidden, 404), (shown, 200)):
        transport = httpx.ASGITransport(app=WsgiToAsgi(app))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            spec = await c.get("/api/openapi.json")
            assert spec.status_code == expected
            assert (await c.get("/api/docs")).status_code == expected
            assert (await c.get("/api/health")).status_code == 200  # the API itself runs either way
    assert spec.json()["info"]["title"] == "PitchFund API"
    assert spec.json()["paths"]["/api/auth/login"]["post"]["operationId"] == "login_api_auth_login_post"


# =============================================================================
# B7: headers
# =============================================================================
async def test_a_non_utf8_header_byte_is_not_a_server_error(client):
    response = await client.get("/api/health", headers={"X-Odd": b"caf\xe9 \xff"})
    assert response.status_code == 200


async def test_request_ids_are_kept_only_when_short_and_safe(client):
    kept = await client.get("/api/health", headers={"X-Request-ID": "web-1234.abc"})
    assert kept.headers["x-request-id"] == "web-1234.abc"
    for bad in ("x" * 500, "two words", "idé"):
        replaced = await client.get("/api/health", headers={"X-Request-ID": bad.encode("latin-1")})
        assert replaced.status_code == 200
        assert replaced.headers["x-request-id"] != bad and len(replaced.headers["x-request-id"]) <= 64
