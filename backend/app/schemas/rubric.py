"""Schemas for the marking rubric and the assignment brief (FR4, IR 3.7.1) - module F."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class LevelBand(BaseModel):
    label: str = Field(max_length=60)
    min: float | None = None
    max: float | None = None
    text: str = Field("", max_length=2000)


class CriterionOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    descriptor: str
    max_score: float
    weight: float
    position: int
    levels: list[LevelBand]
    char_start: int | None = Field(description="Descriptor span in canonical_text (set once confirmed).")
    char_end: int | None


class RubricOut(BaseModel):
    id: uuid.UUID
    version_no: int
    is_current: bool
    status: str = Field(description="parsed (waiting for review) | confirmed")
    parse_method: str
    source_filename: str | None
    uploaded_at: datetime
    confirmed_at: datetime | None
    criteria: list[CriterionOut]
    quality_report: dict[str, Any] | None = Field(None, description="Lecturer only.")
    source_text: str | None = Field(None, description="Extracted upload text (lecturer only).")
    canonical_text: str | None = None
    download_url: str | None = None


class RubricView(BaseModel):
    campaign_id: uuid.UUID
    campaign_status: str
    can_edit: bool = Field(description="The lecturer may upload/edit the rubric (draft or open campaigns).")
    rubric: RubricOut | None


class CriterionIn(BaseModel):
    code: str = Field(min_length=1, max_length=12)
    title: str = Field(min_length=1, max_length=200)
    descriptor: str = Field("", max_length=8000)
    max_score: float = Field(gt=0, le=1000)
    weight: float | None = Field(None, ge=0, le=1, description="Fraction (0.25 = 25%); blank = in proportion to marks.")
    levels: list[LevelBand] = Field(default_factory=list, max_length=12)


class CriteriaUpdate(BaseModel):
    criteria: list[CriterionIn] = Field(min_length=1, max_length=30)


class BriefSection(BaseModel):
    heading: str | None
    char_start: int
    char_end: int


class BriefOut(BaseModel):
    id: uuid.UUID
    version_no: int
    status: str
    source_filename: str | None
    uploaded_at: datetime
    text: str
    sections: list[BriefSection]
    download_url: str | None = None


class BriefView(BaseModel):
    campaign_id: uuid.UUID
    can_edit: bool
    brief: BriefOut | None
