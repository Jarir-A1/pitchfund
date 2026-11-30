"""The one error format of the API (app/web/errors.py), for the OpenAPI document."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    code: str = Field(description="Stable, machine-readable code the frontend switches on, e.g. CAP_EXCEEDED.")
    message: str = Field(description="Plain English that can be shown to the user as it is.")
    field: str | None = Field(None, description="The form field at fault, e.g. 'amount' or 'member_emails.1'.")
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    """Every error response: 4xx and 5xx, including 422 VALIDATION_ERROR."""

    error: ErrorDetail
