"""Logging: readable lines in development, one JSON object per line in production
(structured logging, IR Figure 12 cross-cutting concerns)."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from app.config import settings


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def setup_logging() -> None:
    root = logging.getLogger()
    if getattr(root, "_pitchfund_configured", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    if settings.log_json:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level.upper())
    for noisy in ("httpx", "httpcore", "httpx2", "asyncio", "pdfminer", "urllib3", "huggingface_hub", "botocore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._pitchfund_configured = True  # type: ignore[attr-defined]
