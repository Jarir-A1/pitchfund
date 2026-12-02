"""Schemas for team submissions (FR7, FR8, NFR7) - module F."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ProposalSlot(BaseModel):
    filename: str
    status: str = Field(description="none | processing | ready | failed")
    word_count: int | None = None
    error: str | None = Field(None, description="Plain-English reason when status is failed.")
    size: int | None = None
    download_url: str


class SlidesSlot(BaseModel):
    filename: str
    size: int | None = None
    download_url: str


class VideoSlot(BaseModel):
    url: str
    provider: str = Field(description="youtube | vimeo | drive | onedrive | link")


class SanitisationSummary(BaseModel):
    """What the safety checks removed from the proposal (NFR7). Counts for everyone; the
    removed text itself only for the lecturer."""

    hidden_text_removed: int = Field(description="Invisible characters dropped (white, tiny, off-page, hidden).")
    instruction_like_removed: int = Field(description="Instruction-like passages replaced with a placeholder.")
    flags: list[str] = Field(default_factory=list, description="Rule ids that fired.")
    hidden_samples: list[dict[str, Any]] | None = Field(None, description="Lecturer only.")
    injection_spans: list[dict[str, Any]] | None = Field(None, description="Lecturer only.")


class SubmissionVersion(BaseModel):
    id: uuid.UUID
    version_no: int
    is_current: bool
    change_summary: str
    submitted_by: uuid.UUID | None
    submitted_by_name: str | None
    submitted_at: datetime
    proposal: ProposalSlot | None
    slides: SlidesSlot | None
    video: VideoSlot | None
    sanitisation: SanitisationSummary | None


class UploadLimits(BaseModel):
    proposal_mb: int
    slides_mb: int
    proposal_types: list[str]
    slides_types: list[str]


class SubmissionView(BaseModel):
    team_id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_status: str
    can_upload: bool = Field(description="True for team members while the campaign is open or funding.")
    limits: UploadLimits
    current: SubmissionVersion | None
    history: list[SubmissionVersion] = Field(description="Every version, newest first.")


class VideoRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500, description="An https:// link (YouTube, Vimeo, Google Drive, ...).")


# =============================================================================
# Direct uploads to S3 (decision D10)
# =============================================================================
class DirectUploadRequest(BaseModel):
    """Step 1: ask to upload one file straight to storage."""

    filename: str = Field(min_length=1, max_length=255, description="The file's name, as the browser has it.")
    size: int = Field(ge=0, description="The file's size in bytes (checked against the limit before uploading).")


class DirectUploadTicket(BaseModel):
    """`direct` false: this server keeps files itself - send the file to the normal upload
    route (multipart). `direct` true: POST `fields` and then the file (as the last part,
    named `file`) to `url`, then call .../direct-upload/complete with `token`."""

    direct: bool
    url: str | None = None
    fields: dict[str, str] = Field(default_factory=dict)
    token: str | None = Field(None, description="Signed proof of this ticket, for the complete call.")
    max_bytes: int
    expires_in: int = Field(0, description="Seconds the upload form stays valid.")


class DirectUploadComplete(BaseModel):
    """Step 3: the file is in storage; check it and save the new version."""

    token: str = Field(min_length=10, max_length=4000)
