"""Response bodies for the campaign audit trail (FR31, FR32, NFR12; module B)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class AuditEntryOut(BaseModel):
    """One hash-chained audit entry. `summary` is a plain-English sentence for the timeline;
    `payload` keeps the exact data that was hashed."""

    id: int
    created_at: datetime
    action: str
    summary: str
    actor_user_id: UUID | None
    actor_name: str | None
    actor_role: str | None
    entity_type: str | None
    entity_id: str | None
    payload: dict[str, Any]
    prev_hash: str
    hash: str


class AuditPage(BaseModel):
    entries: list[AuditEntryOut]
    has_more: bool
    next_before_id: int | None = Field(None, description="Pass as before_id to load the next (older) page.")


class AuditVerifyOut(BaseModel):
    """Result of recomputing every hash in the lecturer's chain. The chain covers all of the
    lecturer's campaigns, so one edited row anywhere is detected."""

    intact: bool
    checked: int
    first_broken_id: int | None
    campaign_entries: int
    checked_at: datetime
    message: str
