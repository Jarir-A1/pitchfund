"""Responses that download a file instead of returning JSON."""

from __future__ import annotations

from urllib.parse import quote

from flask import Response


def attachment(data: bytes, filename: str, mimetype: str) -> Response:
    """An export made by PitchFund (CSV, zip): the name is ours, plain ASCII."""
    response = Response(data, status=200, content_type=mimetype)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def stored_file(data: bytes, filename: str, mime: str | None) -> Response:
    """A file someone uploaded. Always an attachment with `nosniff`, so an uploaded document
    can never be rendered as a web page inside the PitchFund origin (stored XSS); the name is
    given as plain ASCII and, in full, as UTF-8 (RFC 6266)."""
    ascii_name = filename.encode("ascii", "ignore").decode() or "download"
    ascii_name = ascii_name.replace('"', "").replace("\\", "")
    response = Response(data, status=200, content_type=mime or "application/octet-stream")
    response.headers["Content-Disposition"] = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    return response
