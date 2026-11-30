"""/api/files: download the stored ORIGINAL of a rubric, brief or submission file.

Authorisation (row-level security first hides other tenants and campaigns; these checks
add the application rules on top):

  rubric      the owning lecturer (any version); participants: the rubric in force
  brief       the owning lecturer (any version); participants: the current brief
  submission  the owning lecturer and the team's members (any version);
              other participants of the campaign: the CURRENT proposal/slides only,
              external investors never for a low-visibility team (FR20), and the
              proposal only from the funding window on - the same rule as the pitch
              page's full proposal (services/pitches.may_read_proposal, IR 3.4.5)

Files are always sent as attachments with `nosniff`, so an uploaded document can never
be rendered as a web page inside the PitchFund origin (stored XSS).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.api.deps import Scope, scoped
from app.core.errors import AppError, Forbidden, NotFound
from app.core.storage import get_storage
from app.db.models import Brief, Campaign, Rubric, Submission
from app.services.access import (
    is_team_member,
    load_campaign,
    load_team,
    require_lecturer,
    require_participant,
)
from app.services.pitches import may_read_proposal, proposal_not_yet_visible
from app.services.rubric import confirmed_rubric
from app.services.visibility import team_listed_for, viewer_from_scope

router = APIRouter(tags=["files"])

ReaderScope = Annotated[Scope, Depends(scoped("lecturer", "student", "investor"), scope="function")]
FileSlot = Literal["proposal", "slides"]
CHUNK = 64 * 1024
_FILE_RESPONSE = {200: {"content": {"application/octet-stream": {}}, "description": "The original file."}}


def _attachment(data: bytes, filename: str, mime: str | None) -> StreamingResponse:
    ascii_name = filename.encode("ascii", "ignore").decode() or "download"
    ascii_name = ascii_name.replace('"', "").replace("\\", "")
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Content-Length": str(len(data)),
    }

    def body() -> Iterator[bytes]:
        for start in range(0, len(data), CHUNK):
            yield data[start : start + CHUNK]

    return StreamingResponse(body(), media_type=mime or "application/octet-stream", headers=headers)


async def _read(key: str | None, what: str) -> bytes:
    if not key:
        raise NotFound(f"There is no {what} file to download.")
    try:
        return await get_storage().get(key)
    except AppError as exc:
        if exc.code != "FILE_NOT_FOUND":
            raise
        raise NotFound(f"The {what} file is no longer stored. Ask for it to be uploaded again.") from exc


async def _campaign_reader(s: Scope, campaign_id: uuid.UUID) -> tuple[Campaign, bool]:
    """(campaign, is_owner_lecturer). Participants must belong to the campaign."""
    if s.user.role == "lecturer":
        campaign = await load_campaign(s, campaign_id)
        require_lecturer(s, campaign)
        return campaign, True
    return await require_participant(s, campaign_id), False


@router.get(
    "/files/rubric/{rubric_id}",
    response_class=StreamingResponse,
    responses=_FILE_RESPONSE,
    summary="Download an uploaded rubric file",
)
async def rubric_file(rubric_id: uuid.UUID, s: ReaderScope) -> StreamingResponse:
    rubric = await s.session.get(Rubric, rubric_id)
    if rubric is None:
        raise NotFound("That rubric does not exist or you do not have access to it.")
    campaign, owner = await _campaign_reader(s, rubric.campaign_id)
    if not owner:
        in_force = await confirmed_rubric(s.session, campaign.id)
        if in_force is None or in_force.id != rubric.id:
            raise Forbidden("Only the confirmed rubric of this campaign can be downloaded.")
    data = await _read(rubric.storage_key, "rubric")
    return _attachment(data, rubric.source_filename or "rubric", rubric.mime_type)


@router.get(
    "/files/brief/{brief_id}",
    response_class=StreamingResponse,
    responses=_FILE_RESPONSE,
    summary="Download an uploaded assignment brief file",
)
async def brief_file(brief_id: uuid.UUID, s: ReaderScope) -> StreamingResponse:
    brief = await s.session.get(Brief, brief_id)
    if brief is None:
        raise NotFound("That brief does not exist or you do not have access to it.")
    _, owner = await _campaign_reader(s, brief.campaign_id)
    if not owner and not brief.is_current:
        raise Forbidden("Only the current brief can be downloaded.")
    data = await _read(brief.storage_key, "brief")
    return _attachment(data, brief.source_filename or "brief", brief.mime_type)


@router.get(
    "/files/submission/{submission_id}/{slot}",
    response_class=StreamingResponse,
    responses=_FILE_RESPONSE,
    summary="Download a submitted proposal or slides file",
)
async def submission_file(submission_id: uuid.UUID, slot: FileSlot, s: ReaderScope) -> StreamingResponse:
    submission = await s.session.get(Submission, submission_id)
    if submission is None:
        raise NotFound("That submission does not exist or you do not have access to it.")
    team = await load_team(s, submission.team_id, include_removed=True)
    campaign, owner = await _campaign_reader(s, submission.campaign_id)
    member = s.user.role == "student" and is_team_member(s, team.id)
    if not owner and not member:
        # Other participants see what the team currently pitches, nothing older (FR8),
        # and external investors never see a low-visibility team (FR20).
        viewer = viewer_from_scope(s)
        if not submission.is_current or not team_listed_for(viewer, team):
            raise Forbidden("You can only download the current files of teams you can see.")
        # S2: the full proposal of another team opens with the funding window, exactly as
        # on the pitch page; before that every team drafts its own idea unseen.
        if slot == "proposal" and not may_read_proposal(campaign, viewer, team):
            raise proposal_not_yet_visible(campaign)
    if slot == "proposal":
        data = await _read(submission.proposal_storage_key, "proposal")
        return _attachment(data, submission.proposal_filename or "proposal", submission.proposal_mime)
    data = await _read(submission.slides_storage_key, "slides")
    return _attachment(data, submission.slides_filename or "slides", submission.slides_mime)
