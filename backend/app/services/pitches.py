"""Browsing pitches, the pitch page and the full proposal (FR16-FR21, IR 3.6.1).

Every response is built for ONE viewer by applying services.visibility:
  * display names become "Team T04" in anonymised mode, and member names go with them (FR19)
  * low-visibility teams never reach external investors, not even as a 404 that differs
    from a missing team (FR20)
  * funding totals come from campaign_team_totals(), which applies FR17 (null = hidden)
  * named backers appear only when the lecturer widened FR18 (team_backers())
  * no ranked sort while the campaign runs (FR21), and never a funding sort while totals
    are hidden - the ORDER of the cards alone would leak the ranking
  * rubric scores are never part of these payloads, so investors cannot receive one
  * external investors never receive students' university emails (PDPA 2010, NFR11)
"""

from __future__ import annotations

import re
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

from sqlalchemy import and_, case, select, text
from sqlalchemy.exc import DBAPIError

from app.api.deps import Scope
from app.core.errors import InvalidState, NotFound
from app.db.enums import BackerVisibility, CampaignStatus, FundingVisibility, ProcessingStatus, TeamRole
from app.db.models import Campaign, Submission, Team, TeamMember, User
from app.rag.text import word_count
from app.schemas.pitches import (
    FundingFigures,
    PitchBacker,
    PitchBrowse,
    PitchBrowseCard,
    PitchMember,
    PitchPage,
    PitchPosition,
    PitchProposal,
    PitchSortOption,
)
from app.services.access import load_team
from app.services.funding import CampaignTotals, WalletState, campaign_totals
from app.services.ledger import (
    MONEY_ROLES,
    closed_window_note,
    format_vd,
    investing_note,
    min_required,
    require_campaign_viewer,
    summarise_wallet,
    teams_available_to,
    viewer_wallet_state,
)
from app.services.visibility import (
    Viewer,
    allowed_sorts,
    funding_note,
    members_visible,
    shuffle_key,
    team_display_name,
    team_is_anonymised,
    team_listed_for,
    viewer_from_scope,
)

SUMMARY_PREVIEW_CHARS = 280
SORT_LABELS: dict[str, str] = {
    "shuffled": "Shuffled (fair order)",
    "name": "Name A-Z",
    "not_backed_first": "Not yet backed first",
    "most_funded": "Most funded",
    "least_funded": "Least funded",
    "most_backers": "Most backers",
}
FUNDING_SORTS = ("most_funded", "least_funded", "most_backers")
CLOSED_STATES = (CampaignStatus.LOCKED, CampaignStatus.REVIEW, CampaignStatus.PUBLISHED, CampaignStatus.ARCHIVED)
# IR 3.4.5: students' biggest worry (36.4%) was ideas converging on the most popular
# pitch, and the IR names hiding pitches until submissions are in as the remedy. Other
# teams' FULL proposals therefore open with the funding window (when investors need them
# to decide); before that each team drafts unseen. Own team and lecturer can always read.
PROPOSAL_PUBLIC_STATES = (CampaignStatus.FUNDING, *CLOSED_STATES)

_TEAM_NOT_FOUND = "That team does not exist or you do not have access to it."  # same text as access.load_team


# =============================================================================
# Pure helpers (unit-tested directly)
# =============================================================================
def participant_totals_visible(
    funding_visibility: str, status: str, investments: int | None, threshold: int, *, current: bool = False
) -> bool:
    """Python mirror of the FR17 rule inside campaign_team_totals() (security_sql.py).

    Used where asking the database for every event would be wasteful (the SSE stream);
    a parity test keeps the two definitions identical. `investments=None` means "not
    known": the threshold mode then keeps the `current` answer."""
    closed = status in CLOSED_STATES
    if funding_visibility == FundingVisibility.LIVE:
        return True
    if funding_visibility == FundingVisibility.REVEALED_AT_CLOSE:
        return closed
    if funding_visibility == FundingVisibility.HIDDEN_UNTIL_THRESHOLD:
        if closed:
            return True
        return current if investments is None else investments >= threshold
    return False  # lecturer_only, and any unknown mode fails closed


def viewer_sees_totals(viewer: Viewer, campaign: Campaign, totals: CampaignTotals) -> bool:
    """Whether this viewer sees funding figures right now (FR17).

    The database function decides whenever it returned rows. With no active teams it
    returns none, and funding.campaign_totals() then reports `visible=True` by default,
    so the rule is applied here instead (a hidden-mode campaign must say "hidden")."""
    if viewer.is_lecturer:
        return True
    if totals.teams:
        return totals.visible
    return participant_totals_visible(
        campaign.funding_visibility, campaign.status, totals.investments or 0, campaign.funding_threshold
    )


def sort_options_for(viewer: Viewer, campaign: Campaign, totals_visible: bool) -> list[PitchSortOption]:
    """FR21 via visibility.allowed_sorts, minus funding sorts whenever totals are hidden."""
    keys = [k for k in allowed_sorts(viewer, campaign) if k in SORT_LABELS and (totals_visible or k not in FUNDING_SORTS)]
    return [PitchSortOption(key=k, label=SORT_LABELS[k]) for k in keys]


def resolve_sort(requested: str | None, options: list[PitchSortOption], *, running: bool) -> tuple[str, str | None]:
    """The sort to apply, and a note when the requested one is not available to this viewer."""
    keys = {option.key for option in options}
    if requested is None or requested in keys:
        return requested or "shuffled", None
    if running:
        reason = "There is no funding leaderboard while the campaign is running"
    else:
        reason = "Funding totals are hidden, so pitches cannot be ranked by funding"
    return "shuffled", f"{reason}. Pitches are shown in a fair shuffled order instead."


def summary_preview(summary: str, limit: int = SUMMARY_PREVIEW_CHARS) -> tuple[str, bool]:
    """Card preview of at most `limit` characters, cut at a word boundary (FR16)."""
    flat = " ".join((summary or "").split())
    if len(flat) <= limit:
        return flat, False
    cut = flat[: limit - 1]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,.;:-") + "…", True


_YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {"youtube.com", "youtube-nocookie.com", "music.youtube.com"}
_VIMEO_HASH = re.compile(r"^[0-9a-f]{6,}$")
_TIMESTAMP = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$")


def safe_video_url(url: str | None) -> str | None:
    """Only absolute http(s) links leave the API, so a stored 'javascript:' URL can never
    become a clickable link in the interface."""
    candidate = (url or "").strip()
    if not candidate:
        return None
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return candidate


def _start_seconds(value: str) -> int | None:
    """YouTube start time: '90', '90s', '1m30s' or '1h2m3s' -> seconds."""
    value = value.strip().lower()
    if not value:
        return None
    match = _TIMESTAMP.match(value)
    if not match or not any(match.groups()):
        return None
    hours, minutes, seconds = (int(group) if group else 0 for group in match.groups())
    return (hours * 3600 + minutes * 60 + seconds) or None


def _youtube_id(host: str, segments: list[str], query: dict[str, list[str]]) -> str | None:
    if host == "youtu.be":
        candidate = segments[0] if segments else ""
    elif segments[:1] == ["watch"]:
        candidate = (query.get("v") or [""])[0]
    elif len(segments) >= 2 and segments[0] in ("shorts", "embed", "live", "v"):
        candidate = segments[1]
    else:
        candidate = ""
    return candidate if _YOUTUBE_ID.match(candidate) else None


def _vimeo_embed(segments: list[str], query: dict[str, list[str]]) -> str | None:
    numeric = [i for i, segment in enumerate(segments) if segment.isascii() and segment.isdigit()]
    if not numeric:
        return None
    index = numeric[0]
    privacy_hash = (query.get("h") or [""])[0]
    if not privacy_hash and index + 1 < len(segments):
        privacy_hash = segments[index + 1]  # unlisted videos: vimeo.com/<id>/<hash>
    params = {"h": privacy_hash} if _VIMEO_HASH.match(privacy_hash) else {}
    params["dnt"] = "1"  # do-not-track player (NFR11)
    return f"https://player.vimeo.com/video/{segments[index]}?{urlencode(params)}"


def video_embed(url: str | None) -> tuple[str | None, str | None]:
    """(embed_url, provider) for YouTube (youtu.be, watch, shorts, embed, live) and Vimeo
    links; (None, None) for anything else. YouTube uses the privacy-enhanced
    youtube-nocookie.com player and keeps a start time (?t=1m30s)."""
    safe = safe_video_url(url)
    if safe is None:
        return None, None
    parts = urlsplit(safe)
    host = (parts.hostname or "").lower()
    for prefix in ("www.", "m."):
        host = host.removeprefix(prefix)
    segments = [segment for segment in parts.path.split("/") if segment]
    query = parse_qs(parts.query)
    if host == "youtu.be" or host in _YOUTUBE_HOSTS:
        video_id = _youtube_id(host, segments, query)
        if video_id is None:
            return None, None
        start = _start_seconds((query.get("t") or query.get("start") or [""])[0])
        suffix = f"?start={start}" if start else ""
        return f"https://www.youtube-nocookie.com/embed/{video_id}{suffix}", "youtube"
    if host in ("vimeo.com", "player.vimeo.com"):
        embed = _vimeo_embed(segments, query)
        return (embed, "vimeo") if embed else (None, None)
    return None, None


def proposal_ready(submission: Submission | None) -> bool:
    return (
        submission is not None
        and submission.proposal_status == ProcessingStatus.READY
        and submission.proposal_text is not None
    )


def may_read_proposal(campaign: Campaign, viewer: Viewer, team: Team) -> bool:
    """Own team and lecturer always; other participants from the funding window on.
    Applied to the proposal TEXT here and to the proposal FILE download (routes/files.py)."""
    return viewer.is_lecturer or viewer.owns(team.id) or campaign.status in PROPOSAL_PUBLIC_STATES


def proposal_not_yet_visible(campaign: Campaign) -> InvalidState:
    """The one refusal for both ways of reading another team's proposal too early."""
    return InvalidState(
        "Other teams' full proposals open when the funding window starts, so every team drafts its own idea first.",
        code="PROPOSAL_NOT_YET_VISIBLE",
        details={"status": campaign.status},
    )


def _missing_proposal_note(submission: Submission | None) -> str:
    status = submission.proposal_status if submission is not None else ProcessingStatus.NONE
    if status == ProcessingStatus.PROCESSING:
        return "The latest proposal is still being processed. Try again in a minute."
    if status == ProcessingStatus.FAILED:
        return "The latest proposal upload could not be read, so there is no text to show."
    return "This team has not uploaded a proposal yet."


# =============================================================================
# Data loading
# =============================================================================
async def _listed_teams(s: Scope, campaign_id: uuid.UUID, viewer: Viewer) -> list[tuple[Team, Submission | None]]:
    """Active teams listed for this viewer, each with its current submission (if any)."""
    rows = await s.session.execute(
        select(Team, Submission)
        .outerjoin(Submission, and_(Submission.team_id == Team.id, Submission.is_current.is_(True)))
        .where(Team.campaign_id == campaign_id, Team.removed_at.is_(None))
        .order_by(Team.code)
    )
    return [(team, submission) for team, submission in rows.all() if team_listed_for(viewer, team)]


async def _current_submission(s: Scope, team_id: uuid.UUID) -> Submission | None:
    rows = await s.session.execute(select(Submission).where(Submission.team_id == team_id, Submission.is_current.is_(True)))
    return rows.scalars().first()


async def _members(s: Scope, team: Team, *, with_email: bool) -> list[PitchMember]:
    """Names and lead flag; emails only for viewers inside the university. An external
    investor has no reason to receive a student's address (PDPA 2010, NFR11)."""
    lead_first = case((TeamMember.role_in_team == TeamRole.LEAD.value, 0), else_=1)
    rows = await s.session.execute(
        select(User.full_name, User.email, TeamMember.role_in_team)
        .join(TeamMember, TeamMember.user_id == User.id)
        .where(TeamMember.team_id == team.id, TeamMember.removed_at.is_(None))
        .order_by(lead_first, User.full_name)
    )
    return [
        PitchMember(name=name, is_lead=role == TeamRole.LEAD, email=email if with_email else None)
        for name, email, role in rows.all()
    ]


async def _backers(s: Scope, campaign: Campaign, team: Team, viewer: Viewer) -> tuple[bool, list[PitchBacker] | None]:
    """Named backers (FR18). The database function decides; the pre-check only avoids a
    pointless call, and the SAVEPOINT keeps a refusal from aborting the request."""
    widened = campaign.backer_visibility == BackerVisibility.EVERYONE or (
        campaign.backer_visibility == BackerVisibility.TEAM and viewer.owns(team.id)
    )
    if not (viewer.is_lecturer or widened):
        return False, None
    try:
        async with s.session.begin_nested():
            rows = (
                await s.session.execute(
                    text("SELECT full_name, kind, amount, last_at FROM team_backers(:t)"), {"t": team.id}
                )
            ).all()
    except DBAPIError:
        return False, None
    return True, [
        PitchBacker(name=row.full_name, kind=row.kind, amount=int(row.amount), last_at=row.last_at) for row in rows
    ]


# =============================================================================
# Building blocks
# =============================================================================
def _figures(visible: bool, totals: CampaignTotals, team_id: uuid.UUID) -> FundingFigures | None:
    if not visible:
        return None
    team = totals.teams.get(team_id)
    if team is None or team.total is None:
        return FundingFigures(total=0, backers=0)
    return FundingFigures(total=team.total, backers=team.backers or 0)


def _card(
    team: Team,
    submission: Submission | None,
    campaign: Campaign,
    viewer: Viewer,
    figures: FundingFigures | None,
    holdings: dict[uuid.UUID, int],
) -> PitchBrowseCard:
    preview, truncated = summary_preview(team.summary)
    mine = holdings.get(team.id, 0)
    cap_left = max(0, campaign.investment_cap - mine)
    return PitchBrowseCard(
        team_id=team.id,
        display_name=team_display_name(viewer, campaign, team),
        code=team.code,
        anonymised=team_is_anonymised(viewer, campaign, team),
        idea=team.idea,
        summary=preview,
        summary_truncated=truncated,
        color_index=team.color_index,
        has_video=submission is not None and safe_video_url(submission.video_url) is not None,
        has_proposal=proposal_ready(submission),
        funding=figures,
        my_investment=mine,
        cap_left=cap_left,
        at_cap=mine > 0 and cap_left == 0,
        is_mine=viewer.owns(team.id),
        low_visibility=team.low_visibility if viewer.is_lecturer or viewer.owns(team.id) else None,
    )


def _matches(team: Team, display_name: str, query: str) -> bool:
    """Search only what this viewer can see: never the real name of an anonymised team."""
    if not query:
        return True
    highlights = [str(item) for item in (team.highlights or [])]
    haystack = " ".join([display_name, team.code, team.idea, team.summary, *highlights]).casefold()
    return query.casefold() in haystack


def _sort_cards(cards: list[PitchBrowseCard], key: str, viewer: Viewer, campaign_id: uuid.UUID) -> list[PitchBrowseCard]:
    shuffled = sorted(cards, key=lambda c: shuffle_key(viewer, campaign_id, c.team_id))
    if key == "name":
        return sorted(cards, key=lambda c: (c.display_name.casefold(), c.code))
    if key == "not_backed_first":
        return sorted(shuffled, key=lambda c: c.my_investment > 0 or c.is_mine)  # stable: shuffle kept inside groups
    if key in FUNDING_SORTS:
        def total(c: PitchBrowseCard) -> int:
            return c.funding.total if c.funding else 0

        def backers(c: PitchBrowseCard) -> int:
            return c.funding.backers if c.funding else 0

        if key == "most_funded":
            return sorted(cards, key=lambda c: (-total(c), c.display_name.casefold()))
        if key == "least_funded":
            return sorted(cards, key=lambda c: (total(c), c.display_name.casefold()))
        return sorted(cards, key=lambda c: (-backers(c), -total(c), c.display_name.casefold()))
    return shuffled


def lecturer_participants_see(campaign: Campaign, totals: CampaignTotals) -> bool:
    """What participants see right now, for the lecturer's banner (staff totals carry the count)."""
    return participant_totals_visible(
        campaign.funding_visibility, campaign.status, totals.investments, campaign.funding_threshold
    )


def _funding_note_for(viewer: Viewer, campaign: Campaign, visible: bool, participants_see: bool | None) -> str:
    if viewer.is_lecturer:
        return f"You always see funding totals. Participants: {funding_note(campaign, bool(participants_see))}"
    return funding_note(campaign, visible)


def _position(campaign: Campaign, team: Team, viewer: Viewer, state: WalletState | None) -> PitchPosition:
    invested = state.holdings.get(team.id, 0) if state else 0
    cap = campaign.investment_cap
    cap_left = max(0, cap - invested)
    wallet_left = max(0, state.balance) if state else 0
    code, reason = _blocker(campaign, team, viewer, state, cap_left)
    return PitchPosition(
        invested=invested,
        cap=cap,
        cap_left=cap_left,
        wallet_left=wallet_left,
        max_investable=0 if code else min(cap_left, wallet_left),
        can_invest=code is None,
        reason=reason,
        reason_code=code,
    )


def _blocker(
    campaign: Campaign, team: Team, viewer: Viewer, state: WalletState | None, cap_left: int
) -> tuple[str | None, str | None]:
    """The first reason the viewer cannot invest in this team (same order as the service)."""
    if viewer.owns(team.id):
        return "SELF_INVESTMENT", "This is your team. You cannot put your own virtual dollars behind your own pitch."
    if campaign.status != CampaignStatus.FUNDING:
        return "FUNDING_CLOSED", closed_window_note(campaign)
    if state is None:
        return "NO_WALLET", "You do not have a wallet in this campaign."
    if state.revoked:
        return "WALLET_REVOKED", "Your wallet for this campaign has been withdrawn by the lecturer."
    if cap_left == 0:
        return (
            "CAP_REACHED",
            f"You have reached the {format_vd(campaign.investment_cap)} cap for this team. Spread the rest across other teams.",
        )
    if state.balance <= 0:
        return "NO_BALANCE", f"Your wallet is empty: you have placed all {format_vd(state.opening_balance)}."
    return None, None


# =============================================================================
# Public service functions
# =============================================================================
async def browse_pitches(
    s: Scope, campaign_id: uuid.UUID, *, sort: str | None = None, q: str | None = None, filter_: str = "all"
) -> PitchBrowse:
    """The browse grid for one viewer (participants and the owning lecturer)."""
    campaign = await require_campaign_viewer(s, campaign_id)
    viewer = viewer_from_scope(s)
    listed = await _listed_teams(s, campaign_id, viewer)
    totals = await campaign_totals(s.session, campaign_id)
    visible = viewer_sees_totals(viewer, campaign, totals)
    state = await viewer_wallet_state(s, campaign_id)
    holdings = state.holdings if state else {}

    options = sort_options_for(viewer, campaign, visible)
    applied, sort_note = resolve_sort(sort, options, running=campaign.status in (CampaignStatus.OPEN, CampaignStatus.FUNDING))
    query = (q or "").strip()
    figures = {team.id: _figures(visible, totals, team.id) for team, _ in listed}
    cards = [
        _card(team, submission, campaign, viewer, figures[team.id], holdings)
        for team, submission in listed
        if _matches(team, team_display_name(viewer, campaign, team), query)
    ]
    if filter_ == "backed":
        cards = [card for card in cards if card.my_investment > 0]
    elif filter_ == "not_backed":
        cards = [card for card in cards if card.my_investment == 0 and not card.is_mine]
    cards = _sort_cards(cards, applied, viewer, campaign_id)

    participants_see = lecturer_participants_see(campaign, totals) if viewer.is_lecturer else None
    # Sum over LISTED teams only: a campaign-wide sum would let an investor subtract the
    # visible teams and learn what low-visibility teams raised (FR20).
    campaign_total = sum(f.total for f in figures.values() if f is not None)
    required = min_required(campaign, teams_available_to(viewer, [team for team, _ in listed]))
    note = investing_note(campaign, state, s.user.role)
    return PitchBrowse(
        campaign_id=campaign.id,
        campaign_title=campaign.title,
        campaign_status=campaign.status,
        sort=applied,
        sort_note=sort_note,
        sort_options=options,
        filter=filter_,
        q=query or None,
        totals_visible=visible,
        funding_note=_funding_note_for(viewer, campaign, visible, participants_see),
        participants_see_totals=participants_see,
        campaign_total=campaign_total if visible else None,
        investments=(totals.investments or 0) if visible else None,
        cap=campaign.investment_cap,
        anonymised=campaign.anonymised_display,
        can_invest=note is None,
        invest_note=note,
        wallet=summarise_wallet(state, required) if state else None,
        total_teams=len(listed),
        teams=cards,
    )


async def _viewable_team(s: Scope, team_id: uuid.UUID) -> tuple[Team, Campaign, Viewer]:
    """Load a team the viewer may open. A low-visibility team looks exactly like a missing
    one to an investor (same status, code and message), so its existence never leaks (FR20)."""
    team = await load_team(s, team_id)
    campaign = await require_campaign_viewer(s, team.campaign_id)
    viewer = viewer_from_scope(s)
    if not team_listed_for(viewer, team):
        raise NotFound(_TEAM_NOT_FOUND)
    return team, campaign, viewer


async def pitch_page(s: Scope, team_id: uuid.UUID) -> PitchPage:
    """The full pitch page: card, members, video, files, funding, backers, my position."""
    team, campaign, viewer = await _viewable_team(s, team_id)
    submission = await _current_submission(s, team.id)
    totals = await campaign_totals(s.session, campaign.id)
    visible = viewer_sees_totals(viewer, campaign, totals)
    participants_see = lecturer_participants_see(campaign, totals) if viewer.is_lecturer else None
    state = await viewer_wallet_state(s, campaign.id)
    members = (
        await _members(s, team, with_email=viewer.role != "investor") if members_visible(viewer, campaign, team) else None
    )
    backers_visible, backers = await _backers(s, campaign, team, viewer)
    video_url = safe_video_url(submission.video_url) if submission else None
    embed_url, provider = video_embed(video_url)

    ready = proposal_ready(submission)
    allowed = may_read_proposal(campaign, viewer, team)
    if not allowed:
        proposal_note = "Other teams' full proposals open when the funding window starts."
    elif not ready:
        proposal_note = _missing_proposal_note(submission)
    else:
        proposal_note = None
    readable = ready and allowed and submission is not None
    slides = bool(submission and submission.slides_storage_key)
    # S2: the id opens /files/submission/{id}/... downloads, so it is only handed out when the
    # viewer may download something from it now: the proposal (same rule as its text) or the
    # slides, which are pitch material like the video and are public to participants.
    downloadable = submission is not None and (readable or slides)
    return PitchPage(
        team_id=team.id,
        campaign_id=campaign.id,
        campaign_status=campaign.status,
        display_name=team_display_name(viewer, campaign, team),
        code=team.code,
        anonymised=team_is_anonymised(viewer, campaign, team),
        idea=team.idea,
        summary=team.summary,
        highlights=[str(item) for item in (team.highlights or [])],
        color_index=team.color_index,
        members=members,
        video_url=video_url,
        embed_url=embed_url,
        video_provider=provider,
        submission_id=submission.id if downloadable and submission else None,
        slides_available=slides,
        proposal_available=readable,
        proposal_note=proposal_note,
        proposal_word_count=submission.proposal_word_count if readable and submission else None,
        proposal_version=submission.version_no if readable and submission else None,
        totals_visible=visible,
        funding_note=_funding_note_for(viewer, campaign, visible, participants_see),
        funding=_figures(visible, totals, team.id),
        backers_visible=backers_visible,
        backers=backers,
        is_mine=viewer.owns(team.id),
        low_visibility=team.low_visibility if viewer.is_lecturer or viewer.owns(team.id) else None,
        position=_position(campaign, team, viewer, state) if s.user.role in MONEY_ROLES else None,
    )


async def proposal_text(s: Scope, team_id: uuid.UUID) -> PitchProposal:
    """The current proposal's normalised text: the full proposal behind the card (FR16)."""
    team, campaign, viewer = await _viewable_team(s, team_id)
    if not may_read_proposal(campaign, viewer, team):
        raise proposal_not_yet_visible(campaign)
    submission = await _current_submission(s, team.id)
    if not proposal_ready(submission):
        raise NotFound(_missing_proposal_note(submission), code="PROPOSAL_NOT_AVAILABLE")
    assert submission is not None and submission.proposal_text is not None
    return PitchProposal(
        team_id=team.id,
        display_name=team_display_name(viewer, campaign, team),
        code=team.code,
        submission_id=submission.id,
        version_no=submission.version_no,
        text=submission.proposal_text,
        word_count=submission.proposal_word_count or word_count(submission.proposal_text),
        submitted_at=submission.submitted_at,
    )
