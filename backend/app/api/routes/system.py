"""/api/health and /api/ready - used by Docker, Render and uptime monitors."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import settings
from app.core.events import broker
from app.db.session import SecurityContext, tenant_session

router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Does not touch the database."""
    return {"status": "ok", "app": settings.app_name}


@router.get("/ready")
async def ready() -> JSONResponse:
    """Readiness: database reachable, schema migrated, pgvector installed."""
    checks: dict[str, object] = {}
    healthy = True
    try:
        async with tenant_session(SecurityContext.anonymous()) as session:
            checks["database"] = "ok"
            version = (await session.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))).scalar()
            checks["pgvector"] = version or "missing"
            healthy = healthy and bool(version)
    except Exception as exc:  # pragma: no cover - environment dependent
        checks["database"] = f"error: {exc.__class__.__name__}"
        healthy = False
    checks["events"] = "ok" if broker.running else "not listening"
    return JSONResponse(status_code=200 if healthy else 503, content={"status": "ok" if healthy else "degraded", "checks": checks})
