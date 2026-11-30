"""One JSON error format for the whole API (the same since semester 1, so the frontend is unchanged):

    {"error": {"code": "CAP_EXCEEDED", "message": "...", "field": "amount", "details": {...}}}

* AppError and its subclasses (app/core/errors.py): their status, code, message and field.
* Request validation (path, query, JSON body, form): 422 VALIDATION_ERROR; `field` names the
  first field at fault ("member_emails.1"), `message` is its plain message, and
  `details.errors` lists every problem with its location (["body", "email"]).
* HTTP errors raised by Flask/werkzeug: 404 NOT_FOUND, 405 METHOD_NOT_ALLOWED,
  413 REQUEST_TOO_LARGE, ...
* Database errors: a trigger's PF_... code becomes its friendly error (translate_db_error);
  anything else is a 500 DATABASE_ERROR without internals.
* Anything unexpected: 500 INTERNAL_ERROR (logged with the traceback, never sent).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from flask import Flask, Response
from sqlalchemy.exc import DBAPIError
from werkzeug.exceptions import HTTPException

from app.config import settings
from app.core.errors import AppError, translate_db_error

log = logging.getLogger("pitchfund.errors")

_HTTP_CODES = {401: "NOT_AUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
_LOCATIONS = ("body", "query", "path")


class RequestValidationFailed(Exception):
    """The request's path, query, body or form did not match its model. `errors` are
    pydantic-style dicts whose `loc` starts with the part of the request: ("body", "email")."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__("request validation failed")
        self.errors = errors


def json_response(body: dict[str, Any], status: int) -> Response:
    payload = json.dumps(body, ensure_ascii=False, default=str, separators=(",", ":"))  # compact, as before
    return Response(payload, status=status, mimetype="application/json")


def error_body(code: str, message: str, *, field: str | None = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "field": field, "details": details or {}}}


def validation_error_response(errors: list[dict[str, Any]]) -> Response:
    first = errors[0] if errors else {}
    loc = [str(part) for part in first.get("loc", ()) if part not in _LOCATIONS]
    message = str(first.get("msg", "Invalid request.")).removeprefix("Value error, ")
    details = {"errors": [{"loc": list(e.get("loc", ())), "msg": e.get("msg")} for e in errors]}
    return json_response(error_body("VALIDATION_ERROR", message, field=".".join(loc) or None, details=details), 422)


def _app_error(exc: AppError) -> Response:
    return json_response(exc.to_body(), exc.status_code)


def _validation(exc: RequestValidationFailed) -> Response:
    return validation_error_response(exc.errors)


def _http(exc: HTTPException) -> Response:
    status = exc.code or 500
    if status == 413:
        message = f"The request is too large. PitchFund accepts at most {settings.max_request_mb} MB per request."
        return json_response(error_body("REQUEST_TOO_LARGE", message), 413)
    response = json_response(error_body(_HTTP_CODES.get(status, "HTTP_ERROR"), exc.name), status)
    if status == 405 and exc.get_headers():  # keep the Allow header of a 405
        for name, value in exc.get_headers():
            if name.lower() == "allow":
                response.headers["Allow"] = value
    return response


def _database(exc: DBAPIError) -> Response:
    translated = translate_db_error(exc)
    if translated is not None:
        return _app_error(translated)
    log.exception("unhandled database error", exc_info=exc)
    return json_response(error_body("DATABASE_ERROR", "A database error occurred."), 500)


def _unexpected(exc: Exception) -> Response:
    # Flask passes HTTPExceptions here too when no more specific handler matched them.
    if isinstance(exc, HTTPException):
        return _http(exc)
    log.exception("unhandled error", exc_info=exc)
    return json_response(error_body("INTERNAL_ERROR", "Something went wrong on our side."), 500)


def install_error_handlers(app: Flask) -> None:
    app.register_error_handler(AppError, _app_error)
    app.register_error_handler(RequestValidationFailed, _validation)
    app.register_error_handler(HTTPException, _http)
    app.register_error_handler(DBAPIError, _database)
    app.register_error_handler(Exception, _unexpected)
