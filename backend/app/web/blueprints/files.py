"""/api/files: download the stored ORIGINAL of a rubric, brief or submission file.

Who may read which file is decided in services/files.py. Files are always sent as
attachments with `nosniff`, so an uploaded document can never be rendered as a web page
inside the PitchFund origin (stored XSS).
"""

from __future__ import annotations

from flask import Response

from app.core.context import Scope
from app.services import files as service
from app.web.downloads import stored_file
from app.web.params import BriefFilePath, RubricFilePath, SubmissionFilePath
from app.web.routing import MEMBER, PFBlueprint

bp = PFBlueprint("files", __name__, tag="files")

_FILE_RESPONSE = {200: {"content": {"application/octet-stream": {}}, "description": "The original file."}}


@bp.get("/files/rubric/<rubric_id>", roles=MEMBER, responses=_FILE_RESPONSE, summary="Download an uploaded rubric file")
async def rubric_file(s: Scope, path: RubricFilePath) -> Response:
    file = await service.rubric_file(s, path.rubric_id)
    return stored_file(file.data, file.filename, file.mime)


@bp.get(
    "/files/brief/<brief_id>", roles=MEMBER, responses=_FILE_RESPONSE, summary="Download an uploaded assignment brief file"
)
async def brief_file(s: Scope, path: BriefFilePath) -> Response:
    file = await service.brief_file(s, path.brief_id)
    return stored_file(file.data, file.filename, file.mime)


@bp.get(
    "/files/submission/<submission_id>/<slot>", roles=MEMBER, responses=_FILE_RESPONSE,
    summary="Download a submitted proposal or slides file",
)
async def submission_file(s: Scope, path: SubmissionFilePath) -> Response:
    file = await service.submission_file(s, path.submission_id, path.slot)
    return stored_file(file.data, file.filename, file.mime)
