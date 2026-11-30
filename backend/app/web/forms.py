"""Multipart upload forms. Each has one required `file` field.

The model names are the ones the OpenAPI document has always used for these request bodies
(frontend/src/app/core/api-types.ts is generated from it), so they are kept as they are."""

from __future__ import annotations

from flask_openapi3 import FileStorage
from pydantic import BaseModel, ConfigDict, Field

from app.core.uploads import UploadedFile


def uploaded(file: FileStorage) -> UploadedFile:
    """The framework-neutral upload the services take (app/core/uploads.py)."""
    return UploadedFile(filename=file.filename, content_type=file.content_type, stream=file.stream)


class RubricUploadForm(BaseModel):
    model_config = ConfigDict(title="Body_upload_rubric_api_campaigns__campaign_id__rubric_post")
    file: FileStorage = Field(description="The document (.pdf, .docx, .txt or .md).")


class BriefUploadForm(BaseModel):
    model_config = ConfigDict(title="Body_upload_brief_api_campaigns__campaign_id__brief_post")
    file: FileStorage = Field(description="The document (.pdf, .docx, .txt or .md).")


class ProposalUploadForm(BaseModel):
    model_config = ConfigDict(title="Body_upload_proposal_api_teams__team_id__submission_proposal_post")
    file: FileStorage = Field(description="The proposal (.pdf or .docx).")


class SlidesUploadForm(BaseModel):
    model_config = ConfigDict(title="Body_upload_slides_api_teams__team_id__submission_slides_post")
    file: FileStorage = Field(description="The slides (.pdf, .ppt or .pptx).")
