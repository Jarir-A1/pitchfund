"""Request and response bodies for teams, members, project rooms and pitch cards (module B).

Limits come from SPEC 4.3: the pitch card is "one screen" (FR16) - an idea line of at most
160 characters, a summary of at most 900 and up to three highlights of 140 each.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

MAX_TEAM_SIZE = 10
IDEA_MAX = 160
SUMMARY_MAX = 900
HIGHLIGHTS_MAX = 3
HIGHLIGHT_MAX = 140

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _required_text(message: str) -> Callable[[str], str]:
    def check(value: str) -> str:
        if not value.strip():
            raise ValueError(message)
        return value.strip()

    return check


def _email(value: str) -> str:
    """Light format check; the university-domain rule (FR5) is applied by the service so
    the error can name the exact address."""
    cleaned = value.strip().lower()
    if not _EMAIL_RE.match(cleaned) or len(cleaned) > 320:
        raise ValueError(f"'{value.strip()}' is not a valid email address.")
    return cleaned


def _emails(values: list[str]) -> list[str]:
    if not values:
        raise ValueError("Add at least one member email.")
    if len(values) > MAX_TEAM_SIZE:
        raise ValueError(f"A team can have at most {MAX_TEAM_SIZE} members.")
    cleaned = [_email(v) for v in values]
    duplicates = sorted({e for e in cleaned if cleaned.count(e) > 1})
    if duplicates:
        raise ValueError(f"Each member can only be listed once: {', '.join(duplicates)}.")
    return cleaned


def _highlights(values: list[str]) -> list[str]:
    cleaned = [v.strip() for v in values if v and v.strip()]
    if len(cleaned) > HIGHLIGHTS_MAX:
        raise ValueError(f"Add at most {HIGHLIGHTS_MAX} highlights.")
    for item in cleaned:
        if len(item) > HIGHLIGHT_MAX:
            raise ValueError(f"Keep each highlight to {HIGHLIGHT_MAX} characters or fewer.")
    return cleaned


TeamName = Annotated[str, Field(max_length=120), AfterValidator(_required_text("Give the team a name."))]
Email = Annotated[str, AfterValidator(_email)]
MemberEmails = Annotated[
    list[str],
    Field(description=f"University emails; the first is the team lead (1-{MAX_TEAM_SIZE})."),
    AfterValidator(_emails),
]
Idea = Annotated[str, Field(max_length=IDEA_MAX, description="One line, at most 160 characters.")]
Summary = Annotated[str, Field(max_length=SUMMARY_MAX, description="The one-screen pitch summary (FR16).")]
Highlights = Annotated[list[str], AfterValidator(_highlights)]


# --------------------------------------------------------------------------- requests
class TeamFormRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: TeamName
    member_emails: MemberEmails
    idea: Idea = ""


class TeamRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: TeamName


class MemberAddRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: Email


class PitchUpdate(BaseModel):
    """PATCH /teams/{id}/pitch. Send only the parts of the card that change."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    idea: Idea | None = None
    summary: Summary | None = None
    highlights: Highlights | None = None


class LowVisibilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    enabled: bool
    reason: Annotated[str, Field(max_length=500)] | None = None


# --------------------------------------------------------------------------- responses
class InviteOut(BaseModel):
    """An invitation (new account) or notification (existing account) that was queued.
    `dev_link` is filled only with the console email backend, so demos work offline."""

    user_id: UUID
    email: str
    full_name: str
    created: bool
    needs_activation: bool
    dev_link: str | None = None


class MemberOut(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role_in_team: str
    activated: bool
    email_verified: bool
    joined_at: datetime


class SubmissionStatus(BaseModel):
    """What the team has handed in, read from its current submission version (FR7, FR8)."""

    submission_id: UUID
    version_no: int
    proposal: bool
    proposal_filename: str | None
    proposal_status: str
    proposal_word_count: int | None
    slides: bool
    slides_filename: str | None
    video: bool
    submitted_at: datetime


class TeamFundingOut(BaseModel):
    total: int | None
    backers: int | None
    investments: int


class TeamRow(BaseModel):
    """One row of the lecturer's team table."""

    id: UUID
    name: str
    code: str
    join_code: str
    idea: str
    color_index: int
    low_visibility: bool
    created_at: datetime
    removed_at: datetime | None = None
    members: list[MemberOut]
    submission: SubmissionStatus | None = None
    funding: TeamFundingOut


class TeamList(BaseModel):
    campaign_id: UUID
    status: str
    can_edit: bool
    teams: list[TeamRow]


class TeamFormResult(BaseModel):
    team: TeamRow
    invites: list[InviteOut]


class MemberResult(BaseModel):
    team: TeamRow
    invite: InviteOut | None = None


class TeamRemoveResult(BaseModel):
    team_id: UUID
    name: str
    refunded_investments: int
    refunded_amount: int
    members_removed: int


class JoinCodeOut(BaseModel):
    team_id: UUID
    join_code: str


class PitchCard(BaseModel):
    idea: str
    summary: str
    highlights: list[str]
    updated_at: datetime


class RoomMember(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role_in_team: str
    is_me: bool
    activated: bool


class RoomCampaign(BaseModel):
    id: UUID
    title: str
    status: str
    status_label: str
    opens_at: datetime | None
    closes_at: datetime | None
    days_left: int | None
    lecturer_name: str
    anonymised_display: bool
    external_investors_enabled: bool


class RoomPermissions(BaseModel):
    can_edit_pitch: bool
    can_set_low_visibility: bool
    can_upload: bool
    can_use_coach: bool
    can_manage_team: bool


class TeamRoom(BaseModel):
    """GET /teams/{id}/room: the private project room header (FR6), members and lecturer only."""

    team_id: UUID
    name: str
    code: str
    join_code: str
    color_index: int
    low_visibility: bool
    viewer_role: str
    pitch: PitchCard
    members: list[RoomMember]
    campaign: RoomCampaign
    submission: SubmissionStatus | None = None
    permissions: RoomPermissions


class LowVisibilityOut(BaseModel):
    team_id: UUID
    low_visibility: bool
    changed: bool
