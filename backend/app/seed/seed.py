"""Demo data. Implemented by the seed module.

Interface used by app.main and the CLI:
    seed_if_empty() -> bool   seed demo data when there are no users yet; True if seeded
    reset_demo()   -> None    wipe all data and seed again (DEMO_MODE only)
"""

from __future__ import annotations


async def seed_if_empty() -> bool:  # replaced by the full implementation
    return False


async def reset_demo() -> None:
    return None
