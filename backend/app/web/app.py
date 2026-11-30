"""The Flask application factory (behind app.create_app()).

    gunicorn "app:create_app()"          the API in production (docker-entrypoint.sh)
    flask --app app:create_app run       a development server

What happens once per process, when the app is created:
  1. the production safety check (app/core/startup.py) refuses unsafe settings;
  2. the error format, CSRF/CORS/body-size/client-address protections and the blueprints
     are installed; the API documentation only when api_docs_enabled();
  3. the first administrator is created from BOOTSTRAP_ADMIN_* when it does not exist yet
     (idempotent, and safe when several processes start together: an advisory lock);
  4. with RUN_WORKER_IN_PROCESS=true (a development convenience only) the background job
     loop starts in a daemon thread. In every real deployment the worker is its own
     process (`python -m app.worker`), and the API never loads the embedding model at start.

Async views: Flask runs each `async def` view in its own short-lived event loop, so the
database engine of this process uses NullPool (app/db/session.py): nothing created on one
event loop is ever reused on another.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Coroutine
from typing import Any

from flask_openapi3 import Info, OpenAPI

from app.config import settings
from app.core.startup import api_docs_enabled, check_production_settings
from app.logging_setup import setup_logging
from app.schemas.errors import ErrorResponse
from app.web.blueprints import BLUEPRINTS
from app.web.docs import install_docs
from app.web.errors import install_error_handlers
from app.web.security import install_security

log = logging.getLogger("pitchfund")

DESCRIPTION = (
    "Simulated academic crowdfunding platform with a hint-only AI Pitch Coach and an "
    "evidence-cited AI Judge. Final Year Project, Asia Pacific University."
)


def _run(coro: Coroutine[Any, Any, Any]) -> Any:
    """Run a start-up coroutine to completion from synchronous code (also when the caller
    already runs an event loop, e.g. a test: then in a helper thread)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result: list[Any] = []
    thread = threading.Thread(target=lambda: result.append(asyncio.run(coro)), name="pitchfund-startup")
    thread.start()
    thread.join()
    return result[0] if result else None


class PitchFundAPI(OpenAPI):
    """flask-openapi3 keeps one path entry per URL and blueprint; two blueprints that serve
    the same URL with different methods (GET /teams/{id}/pitch is a pitch page, PATCH edits
    the card) would otherwise lose the first one's operations from the document."""

    def register_api(self, api: Any, **options: Any) -> None:
        earlier = {uri: self.paths[uri] for uri in api.paths if uri in self.paths}
        super().register_api(api, **options)
        for uri, previous in earlier.items():
            merged = self.paths[uri]
            for method in ("get", "put", "post", "delete", "options", "head", "patch", "trace"):
                if getattr(merged, method, None) is None and getattr(previous, method, None) is not None:
                    setattr(merged, method, getattr(previous, method))


def build_app() -> OpenAPI:
    if settings.environment != "test":
        setup_logging()
    # S7: a production server with a placeholder SECRET_KEY or a wildcard CORS origin stops
    # here (clear log lines, then the process exits) before it accepts a single request.
    check_production_settings()

    app = PitchFundAPI(
        __name__,
        info=Info(title="PitchFund API", version="2.0.0", description=DESCRIPTION),
        doc_ui=False,
        validation_error_status=422,
        validation_error_model=ErrorResponse,
    )
    install_error_handlers(app)
    install_security(app)
    for blueprint in BLUEPRINTS:
        app.register_api(blueprint)
    if api_docs_enabled():
        install_docs(app)

    if settings.environment != "test":
        from app.services.bootstrap import ensure_bootstrap_admin

        _run(ensure_bootstrap_admin())  # FR1: the first administrator never comes from the API
    if settings.run_worker_in_process and settings.environment != "test":
        from app.worker.process import start_in_thread

        start_in_thread()
    log.info("PitchFund API ready (%s)", settings.environment)
    return app
