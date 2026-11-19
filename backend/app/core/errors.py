"""Application errors and their JSON shape.

Every error the API returns has the same body:

    {"error": {"code": "CAP_EXCEEDED", "message": "...", "field": "amount", "details": {...}}}

`code` is stable and machine-readable (the frontend switches on it); `message` is plain
English that can be shown to the user as-is; `field` names the form field at fault.

Database integrity triggers raise exceptions whose message starts with a `PF_...` code
(see migrations/security_sql.py). `translate_db_error` maps them to friendly errors, so
even a rule that only the database enforced reaches the user as a clear message.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("pitchfund.errors")


class AppError(Exception):
    status_code = 400
    code = "BAD_REQUEST"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        field: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.field = field
        self.details = details or {}

    def to_body(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "field": self.field, "details": self.details}}


class NotAuthenticated(AppError):
    status_code = 401
    code = "NOT_AUTHENTICATED"


class Forbidden(AppError):
    status_code = 403
    code = "FORBIDDEN"


class NotFound(AppError):
    status_code = 404
    code = "NOT_FOUND"


class Conflict(AppError):
    status_code = 409
    code = "CONFLICT"


class InvalidState(AppError):
    """The action is not allowed in the campaign's current lifecycle state."""

    status_code = 409
    code = "INVALID_STATE"


class RateLimited(AppError):
    status_code = 429
    code = "RATE_LIMITED"


class ServiceUnavailable(AppError):
    status_code = 503
    code = "SERVICE_UNAVAILABLE"


# PF_ codes raised by database triggers -> (http status, api code, friendly message)
_DB_CODES: dict[str, tuple[int, str, str]] = {
    "PF_CAP_EXCEEDED": (409, "CAP_EXCEEDED", "That would take you over the per-team investment cap."),
    "PF_INSUFFICIENT_BALANCE": (409, "INSUFFICIENT_BALANCE", "You do not have enough virtual dollars left."),
    "PF_SELF_INVEST": (409, "SELF_INVESTMENT", "You cannot invest in your own team."),
    "PF_LEDGER_CLOSED": (409, "FUNDING_CLOSED", "Investing is not open for this campaign right now."),
    "PF_LEDGER_REVOKED": (403, "WALLET_REVOKED", "Your wallet for this campaign has been withdrawn."),
    "PF_LEDGER_SCOPE": (400, "LEDGER_SCOPE", "That team is not part of this campaign."),
    "PF_LEDGER_WALLET": (404, "WALLET_NOT_FOUND", "Wallet not found."),
    "PF_REVERSAL_INVALID": (409, "REVERSAL_INVALID", "That investment cannot be withdrawn."),
    "PF_APPEND_ONLY": (409, "APPEND_ONLY", "This record is permanent and cannot be changed."),
    "PF_GATE_PROPOSAL": (422, "EVIDENCE_GATE", "A proposal quotation did not match the stored text."),
    "PF_GATE_RUBRIC": (422, "EVIDENCE_GATE", "A rubric quotation did not match the criterion."),
    "PF_SUBMISSIONS_CLOSED": (409, "SUBMISSIONS_CLOSED", "Submissions are locked for this campaign."),
    "PF_SUBMISSION_IMMUTABLE": (409, "SUBMISSION_IMMUTABLE", "Upload a new version instead of editing this one."),
    "PF_RUBRIC_IMMUTABLE": (409, "RUBRIC_IMMUTABLE", "A confirmed rubric cannot be edited."),
    "PF_LIFECYCLE": (409, "INVALID_TRANSITION", "That campaign transition is not allowed."),
    "PF_ARCHIVED": (409, "ARCHIVED", "This campaign is archived and read-only."),
    "PF_AUDIT_SCOPE": (403, "FORBIDDEN", "Not permitted."),
    "PF_ADMIN_ONLY": (403, "FORBIDDEN", "Only administrators can do that."),
    "PF_FAIRNESS_SCOPE": (403, "FORBIDDEN", "Not permitted."),
    "PF_SCOPE": (403, "FORBIDDEN", "You do not have access to that."),
}

_PF_RE = re.compile(r"(PF_[A-Z_]+)")


def translate_db_error(exc: BaseException) -> AppError | None:
    """Turn a database exception raised by one of our triggers/constraints into an AppError."""
    text = str(getattr(exc, "orig", exc))
    match = _PF_RE.search(text)
    if match and match.group(1) in _DB_CODES:
        status, code, message = _DB_CODES[match.group(1)]
        return AppError(message, code=code, status_code=status, details={"db": match.group(1)})
    lowered_text = text.lower()
    if "invalid byte sequence" in lowered_text or "0x00" in lowered_text or "unsupported unicode escape" in lowered_text:
        return AppError("The text contains characters that are not allowed.", code="VALIDATION_ERROR", status_code=422)
    if isinstance(exc, IntegrityError):
        lowered = text.lower()
        if "unique" in lowered or "duplicate key" in lowered:
            return Conflict("That already exists.", code="DUPLICATE")
        if "row-level security" in lowered:
            return Forbidden("You do not have access to that.")
        return AppError("The request breaks a data rule.", code="INTEGRITY_ERROR", status_code=409)
    if "row-level security" in text.lower() or "permission denied" in text.lower():
        return Forbidden("You do not have access to that.")
    return None


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_body())

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        loc = [str(p) for p in first.get("loc", []) if p not in ("body", "query", "path")]
        field = ".".join(loc) or None
        message = first.get("msg", "Invalid request.").removeprefix("Value error, ")
        body = AppError(message, code="VALIDATION_ERROR", field=field, status_code=422).to_body()
        body["error"]["details"] = {"errors": [{"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()]}
        return JSONResponse(status_code=422, content=body)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {401: "NOT_AUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(
            exc.status_code, "HTTP_ERROR"
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail), "field": None, "details": {}}},
        )

    @app.exception_handler(DBAPIError)
    async def _db(_: Request, exc: DBAPIError) -> JSONResponse:
        translated = translate_db_error(exc)
        if translated is not None:
            return JSONResponse(status_code=translated.status_code, content=translated.to_body())
        log.exception("unhandled database error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "DATABASE_ERROR", "message": "A database error occurred.", "field": None, "details": {}}},
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "Something went wrong on our side.", "field": None, "details": {}}},
        )
