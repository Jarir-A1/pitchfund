"""The Flask web layer (app/web/): the same HTTP contract as in semester 1.

  CSRF       state-changing /api requests need X-PF-Request: 1
  413        bodies over MAX_REQUEST_MB are refused while they are read
  ProxyFix   exactly one proxy hop is trusted for the client address
  errors     one JSON error format (validation, HTTP errors, unexpected failures)
  CORS, security headers, the session cookie, the OpenAPI document
  NullPool   async views run on per-request event loops; concurrent requests are safe
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from sqlalchemy.pool import NullPool

from app.config import settings
from app.db.session import get_engine
from app.services import ledger
from app.services import me as me_service
from tests.conftest import api_client, asgi_app, login
from tests.test_campaigns import error_of
from tests.test_ledger_api import build_world
from tests.test_submissions import proposal_file, team_setup

ALLOWED_ORIGIN = "http://localhost:3000"  # the test settings' ALLOWED_ORIGINS default


def bare_client(**options: Any) -> httpx.AsyncClient:
    """A client WITHOUT the CSRF header (what a forged cross-site request looks like)."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app()), base_url="http://testserver", **options)


def flask_app() -> Any:
    return asgi_app().wsgi_application


# =============================================================================
# CSRF
# =============================================================================
async def test_state_changing_requests_need_the_csrf_header(factory):
    user = await factory.user("student")
    credentials = {"email": user["email"], "password": "Passw0rd!"}
    async with bare_client() as c:
        assert (await c.get("/api/health")).status_code == 200  # reading needs no header
        error_of(await c.post("/api/auth/login", json=credentials), 403, "CSRF_HEADER_MISSING")
        error_of(await c.post("/api/auth/login", json=credentials, headers={"X-PF-Request": "0"}), 403, "CSRF_HEADER_MISSING")
        assert (await c.post("/api/auth/login", json=credentials, headers={"X-PF-Request": "1"})).status_code == 200


# =============================================================================
# Body size
# =============================================================================
async def test_the_body_limit_follows_the_setting_and_answers_413(client, factory, monkeypatch):
    assert flask_app().config["MAX_CONTENT_LENGTH"] == settings.max_request_mb * 1024 * 1024
    t = await team_setup(factory)
    await login(client, t["alice"]["email"])
    monkeypatch.setitem(flask_app().config, "MAX_CONTENT_LENGTH", 4096)

    too_big = await client.post("/api/auth/login", json={"email": "a@apu.edu.my", "password": "x" * 5000})
    body = error_of(too_big, 413, "REQUEST_TOO_LARGE")
    assert f"{settings.max_request_mb} MB" in body["message"]
    upload = await client.post(f"/api/teams/{t['team_id']}/submission/proposal", files=proposal_file())
    error_of(upload, 413, "REQUEST_TOO_LARGE")


# =============================================================================
# Client address behind the proxy (ProxyFix x_for=1)
# =============================================================================
async def _login_ip(factory, owner_db, headers: dict[str, str]) -> str:
    user = await factory.user("student")
    async with api_client(headers=headers) as c:
        await login(c, user["email"])
    return await owner_db.fetchval("SELECT ip FROM auth_sessions WHERE user_id = $1", user["id"])


async def test_the_client_address_comes_from_the_one_trusted_proxy_hop(factory, owner_db):
    assert await _login_ip(factory, owner_db, {}) == "127.0.0.1"
    assert await _login_ip(factory, owner_db, {"X-Forwarded-For": "203.0.113.7"}) == "203.0.113.7"
    # A client cannot choose its address by sending its own X-Forwarded-For: the proxy
    # appends the real one, and only that last hop is trusted.
    assert await _login_ip(factory, owner_db, {"X-Forwarded-For": "198.51.100.9, 203.0.113.7"}) == "203.0.113.7"


# =============================================================================
# One error format
# =============================================================================
async def test_validation_errors_keep_the_api_error_format(client, factory):
    missing = await client.post("/api/auth/login", json={"email": "a@apu.edu.my"})
    assert missing.status_code == 422
    assert missing.json() == {
        "error": {
            "code": "VALIDATION_ERROR", "message": "Field required", "field": "password",
            "details": {"errors": [{"loc": ["body", "password"], "msg": "Field required"}]},
        }
    }
    no_body = error_of(await client.post("/api/auth/login"), 422, "VALIDATION_ERROR")
    assert no_body["details"]["errors"] == [{"loc": ["body"], "msg": "Field required"}]
    broken = error_of(
        await client.post("/api/auth/login", content=b"{oops", headers={"Content-Type": "application/json"}),
        422, "VALIDATION_ERROR",
    )
    assert broken["details"]["errors"][0]["msg"] == "JSON decode error"

    # Signing in comes first (401), then the parameters are checked (422), as before.
    error_of(await client.get("/api/campaigns/not-a-uuid/pulse"), 401, "NOT_AUTHENTICATED")
    lecturer = await factory.user("lecturer")
    await login(client, lecturer["email"])
    error_of(await client.get("/api/campaigns/not-a-uuid/pulse"), 422, "VALIDATION_ERROR", "campaign_id")


async def test_http_errors_and_unexpected_failures_use_the_same_format(client, factory, monkeypatch):
    unknown = await client.get("/api/no-such-thing")
    assert unknown.status_code == 404
    assert unknown.json() == {"error": {"code": "NOT_FOUND", "message": "Not Found", "field": None, "details": {}}}
    wrong_method = await client.delete("/api/health")
    error_of(wrong_method, 405, "METHOD_NOT_ALLOWED")
    assert "GET" in wrong_method.headers["allow"]

    async def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("internal detail that must not leak")

    monkeypatch.setattr(me_service, "profile", broken)
    user = await factory.user("student")
    await login(client, user["email"])
    failed = await client.get("/api/me/profile")
    error_of(failed, 500, "INTERNAL_ERROR")
    assert "internal detail" not in failed.text


async def test_app_errors_and_database_trigger_errors_keep_their_codes(client, factory, monkeypatch):
    world = await build_world(factory, teams=2)
    await login(client, world.students[0]["email"])
    over_cap = {"team_id": str(world.teams[1]), "amount": 600}  # the default cap is V$500
    # The service refuses first (an AppError) ...
    error_of(await client.post(f"/api/campaigns/{world.campaign}/investments", json=over_cap), 409, "CAP_EXCEEDED")
    # ... and when it is bypassed the database trigger refuses with the same answer (PF_CAP_EXCEEDED).
    monkeypatch.setattr(ledger, "_check_cap", lambda *_args: None)
    refused = await client.post(f"/api/campaigns/{world.campaign}/investments", json=over_cap)
    body = error_of(refused, 409, "CAP_EXCEEDED")
    assert body["message"] == "That would take you over the per-team investment cap."
    assert body["details"] == {"db": "PF_CAP_EXCEEDED"}  # the guard's code, never the SQL or the raw message
    assert "INSERT" not in refused.text and "asyncpg" not in refused.text


# =============================================================================
# CORS, headers, cookie
# =============================================================================
async def test_cors_allows_only_the_configured_origins(client):
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type,x-pf-request"}
    allowed = await client.options("/api/auth/login", headers={"Origin": ALLOWED_ORIGIN, **preflight})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert allowed.headers["access-control-allow-credentials"] == "true"
    refused = await client.options("/api/auth/login", headers={"Origin": "https://evil.example", **preflight})
    assert refused.status_code == 400 and "access-control-allow-origin" not in refused.headers

    simple = await client.get("/api/health", headers={"Origin": ALLOWED_ORIGIN})
    assert simple.headers["access-control-allow-origin"] == ALLOWED_ORIGIN and "Origin" in simple.headers["vary"]
    assert "access-control-allow-origin" not in (await client.get("/api/health", headers={"Origin": "https://evil.example"})).headers


async def test_security_headers_and_the_session_cookie(client, factory):
    health = await client.get("/api/health")
    assert health.headers["x-content-type-options"] == "nosniff" and health.headers["x-frame-options"] == "DENY"
    assert health.headers["cache-control"] == "no-store" and health.headers["x-request-id"]

    user = await factory.user("student")
    session = (await client.post("/api/auth/login", json={"email": user["email"], "password": "Passw0rd!"})).headers
    cookie = session["set-cookie"]
    assert cookie.startswith(f"{settings.session_cookie_name}=") and "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie and "Path=/" in cookie and "Max-Age" not in cookie  # a browser-session cookie
    remembered = await client.post("/api/auth/login", json={"email": user["email"], "password": "Passw0rd!", "remember": True})
    assert f"Max-Age={settings.remember_me_days * 24 * 3600}" in remembered.headers["set-cookie"]


# =============================================================================
# OpenAPI document (the frontend's TypeScript types are generated from it)
# =============================================================================
def _nulls(node: Any) -> int:
    if isinstance(node, dict):
        return int(node.get("default", ...) is None) + sum(_nulls(v) for v in node.values())
    if isinstance(node, list):
        return sum(_nulls(v) for v in node)
    return 0


async def test_the_openapi_document_keeps_its_names(client):
    response = await client.get("/api/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    schemas = spec["components"]["schemas"]
    for name in ("ErrorResponse", "PulseOut", "LoginIn", "InvestRequest", "CampaignDetail",
                 "Body_upload_proposal_api_teams__team_id__submission_proposal_post"):
        assert name in schemas, name
    assert spec["paths"]["/api/auth/login"]["post"]["operationId"] == "login_api_auth_login_post"
    assert {"get", "patch"} <= set(spec["paths"]["/api/teams/{team_id}/pitch"])
    assert spec["paths"]["/api/auth/login"]["post"]["responses"]["422"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse"
    }
    operation_ids = [op["operationId"] for item in spec["paths"].values() for op in item.values()]
    assert len(operation_ids) == len(set(operation_ids))
    assert _nulls(spec) == 0  # no `default: null` (it would make optional fields required in TypeScript)
    assert "/api/campaigns/{campaign_id}/events" not in spec["paths"]  # SSE is gone
    assert (await client.get("/api/docs")).status_code == 200


# =============================================================================
# Async views, NullPool
# =============================================================================
async def test_concurrent_requests_each_get_their_own_connection(factory):
    assert isinstance(get_engine().pool, NullPool)  # nothing pooled across event loops
    world = await build_world(factory, teams=1)
    async with api_client() as c:
        await login(c, world.lecturer["email"])
        answers = await asyncio.gather(*(c.get(f"/api/campaigns/{world.campaign}/pulse") for _ in range(8)))
    assert [a.status_code for a in answers] == [200] * 8


async def test_public_readiness_check_reveals_no_versions(client):
    response = await client.get("/api/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "pgvector": "ok"}}
