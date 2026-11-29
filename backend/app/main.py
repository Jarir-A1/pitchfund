"""FastAPI application entry point.

Run locally:   uv run uvicorn app.main:app --reload --port 8000
API docs:      http://localhost:8000/api/docs
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import (
    admin,
    audit,
    auth,
    campaigns,
    coach,
    evaluation,
    events,
    files,
    integrity,
    investors,
    judging,
    me,
    pitches,
    results,
    rubric,
    submissions,
    system,
    teams,
    wallets,
)
from app.config import settings
from app.core.errors import install_error_handlers
from app.core.events import broker
from app.core.middleware import RequestContextMiddleware
from app.db.session import dispose_engine
from app.logging_setup import setup_logging

log = logging.getLogger("pitchfund")

ROUTERS = (
    system, auth, me, admin, campaigns, rubric, teams, submissions, wallets, pitches,
    investors, coach, judging, results, evaluation, integrity, audit, events, files,
)


_background_tasks: set[asyncio.Task[None]] = set()


def _finish_background_task(task: asyncio.Task[None]) -> None:
    _background_tasks.discard(task)
    if not task.cancelled() and task.exception() is not None:
        log.error("embedding model warm-up failed: %s", task.exception())


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    from app.ai.base import get_ai_config

    ai = get_ai_config(refresh=True)
    log.info("AI coach: %s | AI judge: %s", ai.coach.label, ai.judge.label)
    for warning in ai.warnings:
        log.warning(warning)
    for error in ai.errors:
        log.error(error)

    await broker.start()
    if settings.environment != "test":
        # FR1: the first administrator comes from BOOTSTRAP_ADMIN_* (never from the API).
        from app.services.bootstrap import ensure_bootstrap_admin

        await ensure_bootstrap_admin()
    if settings.run_worker_in_process and settings.environment != "test":
        from app.worker.runner import start_worker

        await start_worker()
    if settings.environment != "test":
        # Load the embedding model in the background so the first upload is not slow. Keep a
        # reference to the task (an unreferenced task may be garbage-collected) and log a
        # failure instead of leaving an "exception was never retrieved" warning.
        from app.rag import embeddings

        task = asyncio.get_running_loop().create_task(embeddings.warmup())
        _background_tasks.add(task)
        task.add_done_callback(_finish_background_task)
    try:
        yield
    finally:
        if settings.run_worker_in_process and settings.environment != "test":
            from app.worker.runner import stop_worker

            await stop_worker()
        await broker.stop()
        await dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(
        title="PitchFund API",
        version="2.0.0",
        description=(
            "Simulated academic crowdfunding platform with a hint-only AI Pitch Coach and an "
            "evidence-cited AI Judge. Final Year Project, Asia Pacific University."
        ),
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    # Added last => outermost: CORS answers pre-flight requests before anything else.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-PF-Request", "X-Request-ID"],
    )
    for module in ROUTERS:
        app.include_router(module.router, prefix="/api")
    return app


app = create_app()
