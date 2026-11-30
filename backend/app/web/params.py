"""Path parameter models shared by the blueprints. An id that is not a UUID is a 422
VALIDATION_ERROR naming the parameter, exactly as before (Flask's own `<uuid:...>`
converter would answer 404 instead)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field


class CampaignPath(BaseModel):
    campaign_id: uuid.UUID


class TeamPath(BaseModel):
    team_id: uuid.UUID


class CampaignTeamPath(BaseModel):
    campaign_id: uuid.UUID
    team_id: uuid.UUID


class CampaignUserPath(BaseModel):
    campaign_id: uuid.UUID
    user_id: uuid.UUID


class TeamUserPath(BaseModel):
    team_id: uuid.UUID
    user_id: uuid.UUID


class TeamSlotPath(BaseModel):
    team_id: uuid.UUID
    slot: Literal["proposal", "slides", "video"]


class LecturerPath(BaseModel):
    lecturer_id: uuid.UUID


class RunPath(BaseModel):
    run_id: uuid.UUID


class ScorePath(BaseModel):
    score_id: uuid.UUID


class EntryPath(BaseModel):
    entry_id: uuid.UUID


class TokenPath(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class RubricFilePath(BaseModel):
    rubric_id: uuid.UUID


class BriefFilePath(BaseModel):
    brief_id: uuid.UUID


class SubmissionFilePath(BaseModel):
    submission_id: uuid.UUID
    slot: Literal["proposal", "slides"]
