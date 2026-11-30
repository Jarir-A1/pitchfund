"""Pure-ASGI middleware (safe for streaming responses such as SSE).

RequestContextMiddleware
  * gives every request an id (X-Request-ID), logs one line per request
  * CSRF guard: state-changing /api requests must carry the header `X-PF-Request: 1`.
    Browsers cannot add custom headers to cross-site requests without a CORS preflight,
    and the API only allows the configured origins, so a forged form post is rejected.
  * adds conservative security headers to API responses
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("pitchfund.http")

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# A client-chosen X-Request-ID is echoed in the response and written to every log line,
# so only short ids made of safe characters are kept; anything else gets a fresh id (B7).
MAX_REQUEST_ID_LENGTH = 64
_REQUEST_ID_RE = re.compile(rf"^[A-Za-z0-9._:-]{{1,{MAX_REQUEST_ID_LENGTH}}}$")
_SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"cache-control", b"no-store"),
]


def decode_headers(raw: list[tuple[bytes, bytes]]) -> dict[str, str]:
    """HTTP header bytes as text. latin-1 maps every byte to a character, so a client that
    sends a non-UTF-8 byte gets a normal answer instead of a 500 (B7); headers this
    middleware reads (X-PF-Request, X-Request-ID) are plain ASCII anyway."""
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in raw}


def request_id_from(value: str | None) -> str:
    """The client's X-Request-ID when it is short and safe, otherwise a fresh one."""
    candidate = (value or "").strip()
    return candidate if _REQUEST_ID_RE.match(candidate) else uuid.uuid4().hex[:16]


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET")
        headers = decode_headers(scope.get("headers", []))
        request_id = request_id_from(headers.get("x-request-id"))
        scope.setdefault("state", {})["request_id"] = request_id

        if path.startswith("/api/") and method not in _SAFE_METHODS and headers.get("x-pf-request") != "1":
            body = json.dumps(
                {
                    "error": {
                        "code": "CSRF_HEADER_MISSING",
                        "message": "This request was blocked because it did not come from the PitchFund app.",
                        "field": None,
                        "details": {},
                    }
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"application/json"), (b"x-request-id", request_id.encode())],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        started = time.perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                raw = list(message.get("headers", []))
                raw.append((b"x-request-id", request_id.encode()))
                if path.startswith("/api/"):
                    existing = {k.lower() for k, _ in raw}
                    raw.extend(h for h in _SECURITY_HEADERS if h[0] not in existing)
                message["headers"] = raw
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            if path.startswith("/api/") and not path.endswith("/events") and path != "/api/health":
                elapsed_ms = (time.perf_counter() - started) * 1000
                log.info("%s %s -> %s (%.0f ms) rid=%s", method, path, status_holder["status"], elapsed_ms, request_id)
