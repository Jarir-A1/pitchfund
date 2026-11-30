"""Start-up safety checks for a production server (S7). Framework-agnostic: the web app
calls `check_production_settings()` once while it is created (app/web/app.py build_app), before
it accepts any request.

A few settings are fine on a laptop but turn a real deployment into an easy target:

  SECRET_KEY a placeholder or short   it peppers every session token and email link hash
                                      and derives the email-outbox key: a guessable value
                                      lets anyone forge or recognise them
  ALLOWED_ORIGINS containing '*'      every website could call the API with the visitor's
                                      cookies (credentialed CORS)

With ENVIRONMENT=production the server REFUSES to start with either (a clear log line per
problem, then an exception that stops the process). COOKIE_SECURE=false only produces a
warning: TLS may legitimately end at a proxy, and the System page repeats the warning.
"""

from __future__ import annotations

import logging

from app.config import Settings, settings

log = logging.getLogger("pitchfund.startup")

MIN_SECRET_KEY_LENGTH = 32


class UnsafeProductionSettings(RuntimeError):
    """Raised at start-up when a production server must not run with its settings."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("Unsafe production settings: " + " | ".join(problems))
        self.problems = problems


def weak_secret_key(value: str) -> bool:
    """The built-in default, a placeholder copied from an example file ("change-me ..."), or
    simply too short to be a real random secret."""
    lowered = value.lower()
    return (
        value == Settings.model_fields["secret_key"].default
        or "change-me" in lowered
        or "change_me" in lowered
        or len(value) < MIN_SECRET_KEY_LENGTH
    )


def api_docs_enabled(config: Settings = settings) -> bool:
    """Serve the interactive API documentation (/api/docs, /api/openapi.json)?
    API_DOCS_ENABLED decides; unset means on everywhere except production, where the full
    map of the API would only help an attacker."""
    if config.api_docs_enabled is not None:
        return config.api_docs_enabled
    return not config.is_production


def startup_problems(config: Settings = settings) -> list[str]:
    """Settings that make a PRODUCTION server unsafe to start (always empty elsewhere)."""
    if not config.is_production:
        return []
    problems: list[str] = []
    if weak_secret_key(config.secret_key):
        problems.append(
            f"SECRET_KEY is a placeholder or shorter than {MIN_SECRET_KEY_LENGTH} characters. "
            "Set a long random value, e.g. the output of: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    if any("*" in origin for origin in config.allowed_origins):
        problems.append(
            "ALLOWED_ORIGINS contains '*'. List the exact web address(es) of the PitchFund app instead, "
            "e.g. https://pitchfund.example.edu: with a wildcard any website could call the API with a "
            "signed-in visitor's cookies."
        )
    return problems


def startup_warnings(config: Settings = settings) -> list[str]:
    """Production settings worth a warning that do not stop the server."""
    if not config.is_production:
        return []
    warnings: list[str] = []
    if not config.cookie_secure:
        warnings.append(
            "COOKIE_SECURE is off: browsers may send the session cookie over plain HTTP. Turn it on "
            "unless the site is served only over HTTPS by a proxy that never forwards HTTP."
        )
    return warnings


def check_production_settings(config: Settings = settings) -> list[str]:
    """Log every warning, then refuse to start (UnsafeProductionSettings) when a setting
    makes the production server unsafe. Returns the warnings when the server may start."""
    warnings = startup_warnings(config)
    for warning in warnings:
        log.warning("%s", warning)
    problems = startup_problems(config)
    if problems:
        for problem in problems:
            log.critical("Refusing to start in production: %s", problem)
        raise UnsafeProductionSettings(problems)
    return warnings
