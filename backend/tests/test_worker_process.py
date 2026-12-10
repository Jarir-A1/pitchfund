"""The worker as its own process and its periodic clean-up.

  heartbeat     python -m app.worker touches WORKER_HEARTBEAT_FILE (Docker's health check)
  maintenance   expired operational records are purged (outbox, rate limits, sessions, jobs)
"""

from __future__ import annotations

import asyncio

from app.config import settings
from app.db.enums import JobKind
from app.worker import process, runner
from app.worker.maintenance import RECORD_RETENTION_DAYS, run_maintenance

KIND = JobKind.PURGE_RETENTION.value


# =============================================================================
# Heartbeat and the worker loop
# =============================================================================
def test_the_heartbeat_file_is_written_or_the_failure_reported(tmp_path):
    target = tmp_path / "run" / "pf-worker-alive"
    assert process.touch_heartbeat(str(target)) is True
    assert target.read_text(encoding="utf-8") == runner.WORKER_ID
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    assert process.touch_heartbeat(str(blocker / "alive")) is False  # logged, never raised


async def test_the_worker_process_beats_and_stops_cleanly(tmp_path, monkeypatch):
    heartbeat = tmp_path / "alive"
    monkeypatch.setattr(settings, "worker_heartbeat_file", str(heartbeat))
    stop = asyncio.Event()
    worker = asyncio.create_task(process.run(stop, warm_up=False))
    for _ in range(100):
        if heartbeat.exists():
            break
        await asyncio.sleep(0.05)
    assert heartbeat.exists(), "the worker never wrote its heartbeat"
    stop.set()
    await asyncio.wait_for(worker, timeout=20)


# =============================================================================
# Maintenance
# =============================================================================
async def test_maintenance_purges_only_expired_operational_records(factory, owner_db):
    old = f"now() - interval '{RECORD_RETENTION_DAYS + 5} days'"
    await owner_db.execute(
        "INSERT INTO rate_limit_hits (limiter, key_hash, hit_at, expires_at) VALUES "
        "('login', 'a', now() - interval '2 hours', now() - interval '1 hour'), ('login', 'b', now(), now() + interval '1 hour')"
    )
    user = await factory.user("student")
    await owner_db.execute(
        f"INSERT INTO auth_sessions (user_id, token_hash, expires_at) VALUES ($1, 'old', {old}), ($1, 'live', now() + interval '1 day')",
        user["id"],
    )
    await owner_db.execute(
        f"INSERT INTO jobs (kind, status, finished_at) VALUES ($1, 'done', {old}), ($1, 'done', now())", KIND
    )

    report = await run_maintenance()

    assert (report["rate_limit_hits"], report["auth_sessions"], report["jobs"]) == (1, 1, 1)
    assert await owner_db.fetchval("SELECT key_hash FROM rate_limit_hits") == "b"
    assert await owner_db.fetchval("SELECT token_hash FROM auth_sessions") == "live"
    assert await owner_db.fetchval("SELECT count(*) FROM jobs") == 1
