"""/api/health and /api/ready - used by Docker, the load balancer and uptime monitors."""

from __future__ import annotations

import json

from flask import Response
from sqlalchemy import text

from app.config import settings
from app.db.session import SecurityContext, tenant_session
from app.web.routing import PUBLIC, PFBlueprint

bp = PFBlueprint("system", __name__, tag="system")

# Documented as before: health answers a string map, ready any JSON object (200 or 503).
_HEALTH_DOC = {200: {"content": {"application/json": {"schema": {
    "type": "object", "additionalProperties": {"type": "string"}, "title": "Response Health Api Health Get",
}}}}}
_READY_DOC = {200: {"content": {"application/json": {"schema": {}}}}}


@bp.get("/health", roles=PUBLIC, transaction=False, summary="Health", responses=_HEALTH_DOC)
async def health() -> dict[str, str]:
    """Liveness: the process is up. Does not touch the database."""
    return {"status": "ok", "app": settings.app_name}


@bp.get("/ready", roles=PUBLIC, transaction=False, summary="Ready", responses=_READY_DOC)
async def ready() -> Response:
    """Readiness: database reachable, schema migrated, pgvector installed. Live updates are
    polled (GET /campaigns/{id}/pulse), so there is no event listener to check any more.
    Public, so it reports "ok" or "missing", never a version number."""
    checks: dict[str, object] = {}
    healthy = True
    try:
        async with tenant_session(SecurityContext.anonymous()) as session:
            checks["database"] = "ok"
            version = (await session.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))).scalar()
            checks["pgvector"] = "ok" if version else "missing"
            healthy = healthy and bool(version)
    except Exception as exc:  # pragma: no cover - environment dependent
        checks["database"] = f"error: {exc.__class__.__name__}"
        healthy = False
    body = {"status": "ok" if healthy else "degraded", "checks": checks}
    return Response(json.dumps(body, separators=(",", ":")), status=200 if healthy else 503, mimetype="application/json")
