"""PitchFund backend.

    gunicorn "app:create_app()"              the API (Flask), see docker-entrypoint.sh
    python -m app.worker                     the background job worker
    python -m app.cli <command>              operator commands
    app.lambda_handlers                      entry points for AWS Lambda (SQS, migrations, schedule)

This module stays tiny: importing `app.<anything>` (the worker, Alembic, the CLI) must not
build the web application.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from flask_openapi3 import OpenAPI


def create_app() -> OpenAPI:
    """The Flask application factory (app/web/app.py)."""
    from app.web.app import build_app

    return build_app()
