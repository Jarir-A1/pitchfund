"""One uploaded file, independent of the web framework.

The web layer builds it from the multipart request (werkzeug's FileStorage); services only
need the name the browser sent, its content type and a way to read the bytes with a limit
(services/submissions.read_upload reads at most `limit + 1` bytes, so an oversized file is
refused without reading all of it)."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import BinaryIO


@dataclass
class UploadedFile:
    filename: str | None
    content_type: str | None
    stream: BinaryIO = field(default_factory=io.BytesIO)

    @classmethod
    def from_bytes(cls, data: bytes, *, filename: str | None = None, content_type: str | None = None) -> UploadedFile:
        return cls(filename=filename, content_type=content_type, stream=io.BytesIO(data))

    async def read(self, size: int = -1) -> bytes:
        """Up to `size` bytes (all when negative). The upload is already on the server
        (memory or a temporary file), so the read itself is quick."""
        return self.stream.read(size)
