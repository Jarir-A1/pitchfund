"""Request-level protections and plumbing, installed on the Flask app by `install_security`.

* Client address: the web container (Caddy) sends exactly ONE clean X-Forwarded-For value,
  the visitor's real address worked out from its own list of trusted proxies. werkzeug's
  ProxyFix(x_for=1, x_proto=1) trusts exactly that one hop, so `request.remote_addr` is the
  visitor (used for rate limits and the audit log) and the scheme follows X-Forwarded-Proto.
* CSRF: state-changing /api requests must carry the header `X-PF-Request: 1`. Browsers
  cannot add a custom header to a cross-site request without a CORS preflight, and only the
  configured origins pass the preflight, so a forged form post is rejected (403).
* Body size: MAX_CONTENT_LENGTH (settings.max_request_mb) refuses a larger body while it is
  read (413), on top of the per-upload limits in services/submissions.py.
* CORS: only settings.allowed_origins, with credentials (the session cookie).
* Request id: every response carries X-Request-ID (the client's id when it is short and
  safe, else a fresh one) and every API request is logged once with it.
* Conservative security headers on API responses.

Header bytes are decoded as latin-1 by the WSGI server (PEP 3333), so a non-UTF-8 byte in
a header can never break a request.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid

from flask import Flask, Response, g, request
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import settings

log = logging.getLogger("pitchfund.http")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "X-PF-Request"
SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("Cache-Control", "no-store"),
)
CORS_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
CORS_HEADERS = ("Content-Type", CSRF_HEADER, "X-Request-ID")
# Requests that are polled or probed constantly are not logged one by one.
QUIET_PATHS = re.compile(r"^/api/(health|ready)$|/pulse$")

# A client-chosen X-Request-ID is echoed in the response and written to every log line,
# so only short ids made of safe characters are kept; anything else gets a fresh id (B7).
MAX_REQUEST_ID_LENGTH = 64
_REQUEST_ID_RE = re.compile(rf"^[A-Za-z0-9._:-]{{1,{MAX_REQUEST_ID_LENGTH}}}$")


def request_id_from(value: str | None) -> str:
    """The client's X-Request-ID when it is short and safe, otherwise a fresh one."""
    candidate = (value or "").strip()
    return candidate if _REQUEST_ID_RE.match(candidate) else uuid.uuid4().hex[:16]


def client_ip() -> str | None:
    """The visitor's address (after ProxyFix), as stored in the audit log and sessions."""
    address = request.remote_addr
    return address[:64] if address else None


def _json_error(status: int, code: str, message: str) -> Response:
    body = {"error": {"code": code, "message": message, "field": None, "details": {}}}
    return Response(json.dumps(body, separators=(",", ":")), status=status, mimetype="application/json")


def _allowed_origin() -> str | None:
    origin = request.headers.get("Origin")
    return origin if origin and origin in settings.allowed_origins else None


def _preflight() -> Response | None:
    """Answer a CORS preflight (OPTIONS + Access-Control-Request-Method): 200 with the allow
    headers for a configured origin, otherwise 400."""
    if request.method != "OPTIONS" or "Access-Control-Request-Method" not in request.headers:
        return None
    origin = _allowed_origin()
    method = request.headers.get("Access-Control-Request-Method", "").upper()
    asked = [h.strip().lower() for h in request.headers.get("Access-Control-Request-Headers", "").split(",") if h.strip()]
    allowed_headers = {h.lower() for h in (*CORS_HEADERS, "Accept", "Accept-Language", "Content-Language")}
    problems = []
    if origin is None:
        problems.append("origin")
    if method not in CORS_METHODS:
        problems.append("method")
    if any(header not in allowed_headers for header in asked):
        problems.append("headers")
    if problems:
        response = Response("Disallowed CORS " + ", ".join(problems), status=400, mimetype="text/plain")
    else:
        response = Response("OK", status=200, mimetype="text/plain")
        response.headers["Access-Control-Allow-Origin"] = origin  # type: ignore[assignment]
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = ", ".join(CORS_METHODS)
        response.headers["Access-Control-Allow-Headers"] = ", ".join(CORS_HEADERS)
        response.headers["Access-Control-Max-Age"] = "600"
    response.vary.add("Origin")
    return response


def _before_request() -> Response | None:
    g.request_id = request_id_from(request.headers.get("X-Request-ID"))
    g.started = time.perf_counter()
    preflight = _preflight()
    if preflight is not None:
        return preflight
    if request.path.startswith("/api/") and request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
        return _json_error(
            403, "CSRF_HEADER_MISSING", "This request was blocked because it did not come from the PitchFund app."
        )
    return None


def _after_request(response: Response) -> Response:
    request_id = getattr(g, "request_id", None) or uuid.uuid4().hex[:16]
    response.headers["X-Request-ID"] = request_id
    if request.path.startswith("/api/"):
        for name, value in SECURITY_HEADERS:
            response.headers.setdefault(name, value)
    origin = _allowed_origin()
    if origin is not None and "Access-Control-Allow-Origin" not in response.headers:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.vary.add("Origin")
    if request.path.startswith("/api/") and not QUIET_PATHS.search(request.path):
        elapsed_ms = (time.perf_counter() - getattr(g, "started", time.perf_counter())) * 1000
        log.info("%s %s -> %s (%.0f ms) rid=%s", request.method, request.path, response.status_code, elapsed_ms, request_id)
    return response


def install_security(app: Flask) -> None:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)  # type: ignore[method-assign]
    app.config["MAX_CONTENT_LENGTH"] = settings.max_request_mb * 1024 * 1024
    app.before_request(_before_request)
    app.after_request(_after_request)
