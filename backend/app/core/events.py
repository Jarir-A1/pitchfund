"""Live campaign events: PostgreSQL LISTEN/NOTIFY -> Server-Sent Events (IR 2.4.4).

Producers call `publish()` INSIDE their database transaction. pg_notify is transactional:
the event is delivered only if the transaction commits, so a rolled-back investment never
moves a funding bar.

Each API process keeps one dedicated LISTEN connection and fans events out to the asyncio
queues of its SSE subscribers. This works unchanged with several API instances because
every instance listens to the same channel.

Event shape (JSON, < 8 KB):
    {"campaign_id": "...", "type": "funding" | "lifecycle" | "submission" | "judge_progress"
                              | "results" | "settings", "data": {...}, "ts": "..."}
Visibility filtering (who may see funding totals, etc.) is applied per subscriber by the
SSE route, not here.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import asyncpg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings

log = logging.getLogger("pitchfund.events")

CHANNEL = "pf_events"
_QUEUE_SIZE = 200


def _asyncpg_dsn() -> str:
    # The SQLAlchemy URL uses asyncpg's keyword "ssl"; a raw DSN expects "sslmode".
    dsn = settings.database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    return dsn.replace("?ssl=", "?sslmode=").replace("&ssl=", "&sslmode=")


async def publish(session: AsyncSession, campaign_id: uuid.UUID, event_type: str, data: dict[str, Any] | None = None) -> None:
    """Queue an event for delivery when the surrounding transaction commits."""
    payload = json.dumps(
        {
            "campaign_id": str(campaign_id),
            "type": event_type,
            "data": data or {},
            "ts": datetime.now(UTC).isoformat(),
        },
        default=str,
    )
    if len(payload.encode()) > 7900:  # NOTIFY payload limit is 8000 bytes
        payload = json.dumps({"campaign_id": str(campaign_id), "type": event_type, "data": {"truncated": True}})
    await session.execute(text("SELECT pg_notify(:channel, :payload)"), {"channel": CHANNEL, "payload": payload})


class EventBroker:
    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._conn: asyncpg.Connection | None = None
        self._watchdog: asyncio.Task[None] | None = None
        self._stopping = False

    @property
    def running(self) -> bool:
        return self._conn is not None and not self._conn.is_closed()

    async def start(self) -> None:
        self._stopping = False
        await self._connect()
        self._watchdog = asyncio.create_task(self._keepalive(), name="pf-events-watchdog")

    async def _connect(self) -> None:
        try:
            self._conn = await asyncpg.connect(_asyncpg_dsn(), statement_cache_size=0)
            await self._conn.add_listener(CHANNEL, self._on_notify)
            log.info("event broker listening on %s", CHANNEL)
        except Exception as exc:  # pragma: no cover - logged and retried by the watchdog
            self._conn = None
            log.warning("event broker could not connect: %s", exc)

    async def _keepalive(self) -> None:
        while not self._stopping:
            await asyncio.sleep(15)
            if self._stopping:
                break
            try:
                if self._conn is None or self._conn.is_closed():
                    await self._connect()
                else:
                    await self._conn.execute("SELECT 1")
            except Exception as exc:  # pragma: no cover
                log.warning("event broker connection lost (%s); reconnecting", exc)
                with contextlib.suppress(Exception):
                    if self._conn is not None:
                        await self._conn.close()
                self._conn = None

    async def stop(self) -> None:
        self._stopping = True
        if self._watchdog:
            self._watchdog.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._watchdog
        if self._conn is not None:
            with contextlib.suppress(Exception):
                await self._conn.remove_listener(CHANNEL, self._on_notify)
                await self._conn.close()
        self._conn = None

    def _on_notify(self, _conn: object, _pid: int, _channel: str, payload: str) -> None:
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            return
        for queue in list(self._subscribers.get(event.get("campaign_id", ""), ())):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # A slow client loses intermediate events; the next one carries fresh totals.
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
                with contextlib.suppress(asyncio.QueueFull):
                    queue.put_nowait(event)

    @contextlib.asynccontextmanager
    async def subscribe(self, campaign_id: uuid.UUID) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        key = str(campaign_id)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_QUEUE_SIZE)
        self._subscribers[key].add(queue)
        try:
            yield queue
        finally:
            self._subscribers[key].discard(queue)
            if not self._subscribers[key]:
                self._subscribers.pop(key, None)

    def subscriber_count(self) -> int:
        return sum(len(v) for v in self._subscribers.values())


broker = EventBroker()
