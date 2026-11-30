"""The pulse: what changed in a campaign, as counters (live updates by polling)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class PulseOut(BaseModel):
    """Poll every few seconds; refetch a view when the counter of its kind moved.

    `types` holds only the kinds of change this viewer may follow: `funding` (only while
    funding totals are visible to you, FR17), `lifecycle`, `settings`, `results`, and for the
    lecturer and team members `submission` (students: their own team's uploads only, FR6);
    `judge_progress` for the lecturer. A counter never carries an amount or a name."""

    seq: int = Field(description="Changes this viewer can follow so far: refetch something when it moves.")
    types: dict[str, int] = Field(description="One counter per kind of change you may follow.")
    ts: datetime = Field(description="Server time of this answer (UTC).")
