"""Run the background worker on its own:  uv run python -m app.worker"""

from __future__ import annotations

import asyncio
import contextlib
import signal

from app.core.events import broker
from app.logging_setup import setup_logging
from app.worker.runner import start_worker, stop_worker


async def main() -> None:
    setup_logging()
    await broker.start()
    await start_worker()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows has no add_signal_handler
            loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await stop_worker()
        await broker.stop()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
