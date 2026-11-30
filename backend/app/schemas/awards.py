"""Review warnings for the award proposals (B2).

A team without any judge score in the run behind the proposals gets a rubric score of 0
(there was nothing to assess), which is easy to miss in a ranking table. These models
list such teams, with the reason, so the lecturer sees them before publishing.

The judging overview and the awards responses are defined in schemas/judging.py; the
same list can be added there as a field named `unscored_teams` (list[UnscoredTeam]).
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

UnscoredReason = Literal["no_proposal", "proposal_processing", "proposal_failed", "not_in_run", "not_scored"]


class UnscoredTeam(BaseModel):
    team_id: uuid.UUID
    team_name: str
    team_code: str
    reason: UnscoredReason = Field(
        description="no_proposal: nothing uploaded; proposal_processing / proposal_failed: the upload was not "
        "ready when the AI Judge ran; not_in_run: the proposal became ready after the run started; "
        "not_scored: the proposal was in the run but no score was stored."
    )
    message: str = Field(description="Plain-English explanation for the lecturer.")


class UnscoredTeamsOut(BaseModel):
    campaign_id: uuid.UUID
    judge_run_id: uuid.UUID | None = Field(description="The run behind the current award proposals.")
    unscored_teams: list[UnscoredTeam] = Field(
        description="Teams whose rubric score counts as 0 because the run holds no score for them."
    )
