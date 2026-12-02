"""The background worker as its own process:  python -m app.worker

    * the job loop (app/worker/runner.py): reading proposals, the AI Judge, emails, ...
    * a heartbeat FILE touched every few seconds (WORKER_HEARTBEAT_FILE, default
      /tmp/pf-worker-alive): Docker's health check reads its age, so a frozen worker is
      restarted even though its process is still alive
    * clean-up every few minutes (app/worker/maintenance.py)
    * the embedding model is loaded in the background at start, so the first upload is
      quick. Only the worker does this: the API process never loads it at start.

The worker keeps one event loop for its whole life, so it uses a small connection pool
(app/db/session.use_connection_pool). `start_in_thread()` runs the same loop inside the API
process when RUN_WORKER_IN_PROCESS=true (a convenience for one development server only).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import threading
from pathlib import Path

from app.config import settings
from app.db.session import dispose_engine, use_connection_pool
from app.worker.maintenance import run_maintenance
from app.worker.runner import WORKER_ID, start_worker, stop_worker

log = logging.getLogger("pitchfund.worker")

HEARTBEAT_EVERY_S = 5.0
MAINTENANCE_EVERY_S = 600.0


def touch_heartbeat(path: str | None = None) -> bool:
    """Write the current time to the heartbeat file. Returns False (and logs once a minute
    at most) when it cannot be written, e.g. a read-only file system."""
    target = Path(path or settings.worker_heartbeat_file)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(WORKER_ID, encoding="utf-8")
        return True
    except OSError as exc:
        log.warning("could not write the heartbeat file %s: %s", target, exc)
        return False


async def _every(seconds: float, stop: asyncio.Event, action: str) -> None:
    """Run one periodic duty until `stop` is set; a failure is logged and retried."""
    while not stop.is_set():
        try:
            if action == "heartbeat":
                await asyncio.to_thread(touch_heartbeat)
            else:
                await run_maintenance()
        except Exception:  # pragma: no cover - logged; the next round tries again
            log.exception("worker %s failed", action)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=seconds)


async def _warm_up_embeddings() -> None:
    try:
        from app.rag import embeddings

        await embeddings.warmup()
    except Exception:  # pragma: no cover - the model loads on first use instead
        log.exception("embedding model warm-up failed")


async def run(stop: asyncio.Event, *, warm_up: bool = True) -> None:
    """The worker until `stop` is set: job loop, heartbeat, maintenance."""
    from app.rag import embeddings

    embeddings.enable_local_model()  # the worker is where vectors are made (the API never loads the model)
    await start_worker()
    duties = [
        asyncio.create_task(_every(HEARTBEAT_EVERY_S, stop, "heartbeat"), name="pf-worker-heartbeat"),
        asyncio.create_task(_every(MAINTENANCE_EVERY_S, stop, "maintenance"), name="pf-worker-maintenance"),
    ]
    if warm_up:
        duties.append(asyncio.create_task(_warm_up_embeddings(), name="pf-embeddings-warmup"))
    try:
        await stop.wait()
    finally:
        await stop_worker()
        for task in duties:
            task.cancel()
        await asyncio.gather(*duties, return_exceptions=True)


async def _main() -> None:
    use_connection_pool()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows has no add_signal_handler
            loop.add_signal_handler(sig, stop.set)
    try:
        await run(stop)
    finally:
        await dispose_engine()


def main() -> None:
    from app.logging_setup import setup_logging

    setup_logging()
    log.info("starting the PitchFund worker %s", WORKER_ID)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_main())


def start_in_thread() -> threading.Thread:
    """RUN_WORKER_IN_PROCESS=true: the job loop in a daemon thread of the API process, with
    an event loop of its own. It shares the API's NullPool engine (no pool to share between
    loops) and does not warm up the embedding model."""

    def target() -> None:
        asyncio.run(run(asyncio.Event(), warm_up=False))

    thread = threading.Thread(target=target, name="pitchfund-worker", daemon=True)
    thread.start()
    log.warning("RUN_WORKER_IN_PROCESS=true: the job loop runs inside the API process (development only)")
    return thread
