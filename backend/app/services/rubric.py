"""Marking rubric and assignment brief management (FR4, FR9, FR10, IR 3.7.1).

Rubric workflow (human in the loop, FR4):
    upload   -> a new PARSED version (heuristic parse) + quality report
    edit     -> PUT criteria while parsed
    reparse  -> optional LLM-assisted parse (anchors only; never rewrites the rubric)
    confirm  -> canonical text + criterion spans + one indexed chunk per criterion;
                from then on the database refuses any change to the canonical text

Changing the rubric is only possible while the campaign is draft or open. Once funding
starts, students have planned their work against the published criteria, so the marking
scheme is frozen (every team is marked against the same scheme; the lifecycle in SPEC 4.1).

The brief can be replaced until submissions close (draft, open, funding): it only feeds
the Coach (IR Table 16), never the Judge.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.ai.base import ProviderError, get_ai_config
from app.ai.providers import get_client
from app.config import settings
from app.core import audit
from app.core.context import CurrentUser, Scope
from app.core.errors import AppError, Conflict, NotFound
from app.core.uploads import UploadedFile
from app.db.enums import CampaignStatus, ParseMethod, RubricStatus
from app.db.models import Brief, Campaign, Rubric, RubricCriterion
from app.db.session import user_session
from app.rag import ingest
from app.rag.chunking import find_headings
from app.rag.rubric_parser import ParsedRubric, parse_rubric, parse_rubric_with_llm
from app.schemas.rubric import (
    BriefOut,
    BriefSection,
    BriefView,
    CriteriaUpdate,
    CriterionOut,
    LevelBand,
    RubricOut,
    RubricView,
)
from app.services.access import (
    TEAM_EDIT_STATES,
    load_campaign,
    require_lecturer,
    require_participant,
    require_status,
)
from app.services.submissions import read_upload

RUBRIC_EDIT_STATES = (CampaignStatus.DRAFT, CampaignStatus.OPEN)
BRIEF_EDIT_STATES = TEAM_EDIT_STATES  # draft, open, funding
DOCUMENT_EXTS = (".pdf", ".docx", ".txt", ".md")


# =============================================================================
# Loading
# =============================================================================
async def current_rubric(session: Any, campaign_id: uuid.UUID) -> Rubric | None:
    row = await session.execute(select(Rubric).where(Rubric.campaign_id == campaign_id, Rubric.is_current.is_(True)))
    return row.scalars().first()


async def confirmed_rubric(session: Any, campaign_id: uuid.UUID) -> Rubric | None:
    """The rubric that is in force: the newest CONFIRMED version.

    Coach and Judge should use this rather than `is_current`: while a lecturer reviews a
    freshly uploaded draft version, the previously confirmed criteria still apply."""
    row = await session.execute(
        select(Rubric)
        .where(Rubric.campaign_id == campaign_id, Rubric.status == RubricStatus.CONFIRMED.value)
        .order_by(Rubric.version_no.desc())
        .limit(1)
    )
    return row.scalars().first()


async def current_brief(session: Any, campaign_id: uuid.UUID) -> Brief | None:
    row = await session.execute(select(Brief).where(Brief.campaign_id == campaign_id, Brief.is_current.is_(True)))
    return row.scalars().first()


def _can_edit_rubric(campaign: Campaign) -> bool:
    return campaign.status in [str(state) for state in RUBRIC_EDIT_STATES]


async def _lecturer_campaign(s: Scope, campaign_id: uuid.UUID, action: str, states: tuple[str, ...]) -> Campaign:
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, states, action)
    return campaign


# =============================================================================
# Output
# =============================================================================
def _criterion_out(c: RubricCriterion) -> CriterionOut:
    return CriterionOut(
        id=c.id,
        code=c.code,
        title=c.title,
        descriptor=c.descriptor_text,
        max_score=float(c.max_score),
        weight=float(c.weight),
        position=c.position,
        levels=[LevelBand(**{k: level.get(k) for k in ("label", "min", "max", "text") if level.get(k) is not None}) for level in c.levels or []],
        char_start=c.char_start,
        char_end=c.char_end,
    )


async def rubric_out(s: Scope, rubric: Rubric, *, lecturer: bool) -> RubricOut:
    await s.session.refresh(rubric)
    criteria = await ingest.load_criteria(s.session, rubric.id)
    return RubricOut(
        id=rubric.id,
        version_no=rubric.version_no,
        is_current=rubric.is_current,
        status=rubric.status,
        parse_method=rubric.parse_method,
        source_filename=rubric.source_filename,
        uploaded_at=rubric.uploaded_at,
        confirmed_at=rubric.confirmed_at,
        criteria=[_criterion_out(c) for c in criteria],
        quality_report=rubric.quality_report if lecturer else None,
        source_text=rubric.source_text if lecturer else None,
        canonical_text=rubric.canonical_text,
        download_url=f"/api/files/rubric/{rubric.id}" if rubric.storage_key else None,
    )


async def rubric_view(s: Scope, campaign_id: uuid.UUID) -> RubricView:
    """Lecturer: the current version (draft or confirmed) with its quality report.
    Participants: only the confirmed criteria ("What you are marked on")."""
    if s.user.role == "lecturer":
        campaign = await load_campaign(s, campaign_id)
        require_lecturer(s, campaign)
        rubric = await current_rubric(s.session, campaign.id)
        out = await rubric_out(s, rubric, lecturer=True) if rubric else None
        return RubricView(campaign_id=campaign.id, campaign_status=campaign.status, can_edit=_can_edit_rubric(campaign), rubric=out)
    campaign = await require_participant(s, campaign_id)
    rubric = await confirmed_rubric(s.session, campaign.id)
    out = await rubric_out(s, rubric, lecturer=False) if rubric else None
    return RubricView(campaign_id=campaign.id, campaign_status=campaign.status, can_edit=False, rubric=out)


# =============================================================================
# Rubric commands
# =============================================================================
async def _audit(s: Scope, campaign: Campaign, action: str, entity_type: str, entity_id: uuid.UUID, payload: dict[str, Any]) -> None:
    await audit.record(
        s.session,
        s.ctx,
        action,
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=payload,
        ip=s.ip,
    )


async def upload_rubric(s: Scope, campaign_id: uuid.UUID, file: UploadedFile) -> RubricView:
    campaign = await _lecturer_campaign(s, campaign_id, "change the rubric", RUBRIC_EDIT_STATES)
    data, filename, mime = await read_upload(file, max_mb=settings.max_upload_mb_document, allowed=DOCUMENT_EXTS, what="rubric")
    rubric = await ingest.ingest_rubric_upload(
        s.session, campaign=campaign, data=data, filename=filename, mime=mime, uploaded_by=s.user.id
    )
    report = rubric.quality_report or {}
    await _audit(
        s, campaign, "rubric.uploaded", "rubric", rubric.id,
        {"version_no": rubric.version_no, "filename": filename, "criteria": report.get("criteria_count", 0)},
    )
    await s.session.flush()
    return await rubric_view(s, campaign.id)


async def _parsed_current(s: Scope, campaign: Campaign) -> Rubric:
    rubric = await current_rubric(s.session, campaign.id)
    if rubric is None:
        raise NotFound("No rubric has been uploaded for this campaign yet.", code="NO_RUBRIC")
    if rubric.status != RubricStatus.PARSED:
        raise Conflict(
            "This rubric has already been confirmed, so its criteria can no longer change. "
            "Upload a new version of the rubric instead.",
            code="RUBRIC_CONFIRMED",
        )
    return rubric


async def update_criteria(s: Scope, campaign_id: uuid.UUID, body: CriteriaUpdate) -> RubricView:
    campaign = await _lecturer_campaign(s, campaign_id, "change the rubric", RUBRIC_EDIT_STATES)
    rubric = await _parsed_current(s, campaign)
    items = [c.model_dump() for c in body.criteria]
    await ingest.replace_criteria(s.session, rubric, items, method=ParseMethod.MANUAL.value)
    await _audit(
        s, campaign, "rubric.criteria_edited", "rubric", rubric.id,
        {"version_no": rubric.version_no, "codes": [c["code"] for c in items]},
    )
    await s.session.flush()
    return await rubric_view(s, campaign.id)


async def reparse_rubric(user: CurrentUser, ip: str | None, campaign_id: uuid.UUID) -> RubricView:
    """LLM-assisted re-parse. Manages its own short transactions because the model call
    may take many seconds and must never hold a database transaction open (SPEC 3)."""
    async with user_session(user.id, user.role) as (session, ctx):
        s = Scope(session=session, ctx=ctx, user=user, ip=ip)
        campaign = await _lecturer_campaign(s, campaign_id, "change the rubric", RUBRIC_EDIT_STATES)
        rubric = await _parsed_current(s, campaign)
        rubric_id, source_text = rubric.id, rubric.source_text

    parsed = await _parse_with_best_parser(source_text)
    if not parsed.criteria:
        raise AppError(
            " ".join(parsed.warnings) or "No criteria were recognised in this rubric.",
            code="RUBRIC_NOT_PARSED",
            status_code=422,
        )

    async with user_session(user.id, user.role) as (session, ctx):
        s = Scope(session=session, ctx=ctx, user=user, ip=ip)
        campaign = await _lecturer_campaign(s, campaign_id, "change the rubric", RUBRIC_EDIT_STATES)
        rubric = await _parsed_current(s, campaign)
        if rubric.id != rubric_id:
            raise Conflict("A new version of the rubric was uploaded meanwhile. Try again.", code="RUBRIC_CHANGED")
        method = ParseMethod.LLM.value if parsed.method == "llm" else ParseMethod.HEURISTIC.value
        await ingest.replace_criteria(s.session, rubric, [c.as_dict() for c in parsed.criteria], method=method, parsed=parsed)
        await _audit(
            s, campaign, "rubric.reparsed", "rubric", rubric.id,
            {"version_no": rubric.version_no, "method": method, "criteria": len(parsed.criteria)},
        )
        await s.session.flush()
        return await rubric_view(s, campaign.id)


async def _parse_with_best_parser(source_text: str) -> ParsedRubric:
    """The Judge's model when one is configured (offline preset -> heuristics). The lecturer
    waits for the answer, so the INTERACTIVE client is used (AI_INTERACTIVE_TIMEOUT_S, at
    most one SDK retry); any provider problem falls back to the heuristic parser."""
    spec = get_ai_config().judge
    if spec.is_offline:
        return parse_rubric(source_text)
    try:
        client = get_client(spec, interactive=True)
    except ProviderError as exc:
        result = parse_rubric(source_text)
        result.warnings.insert(0, f"The AI rubric parser is not available ({exc}), so the built-in parser was used.")
        return result
    if client is None:
        return parse_rubric(source_text)
    return await parse_rubric_with_llm(source_text, client)


async def confirm(s: Scope, campaign_id: uuid.UUID) -> RubricView:
    campaign = await _lecturer_campaign(s, campaign_id, "confirm the rubric", RUBRIC_EDIT_STATES)
    rubric = await _parsed_current(s, campaign)
    await ingest.confirm_rubric(s.session, rubric, confirmed_by=s.user.id)
    criteria = await ingest.load_criteria(s.session, rubric.id)
    await _audit(
        s, campaign, "rubric.confirmed", "rubric", rubric.id,
        {
            "version_no": rubric.version_no,
            "criteria": [
                {"code": c.code, "title": c.title, "max_score": float(c.max_score), "weight": float(c.weight)} for c in criteria
            ],
        },
    )
    await s.session.flush()
    return await rubric_view(s, campaign.id)


# =============================================================================
# Brief
# =============================================================================
def brief_sections(text: str) -> list[BriefSection]:
    """Heading sections of the brief (same heading detection as the brief chunker)."""
    headings = find_headings(text)
    if not headings:
        return [BriefSection(heading=None, char_start=0, char_end=len(text))] if text else []
    sections: list[BriefSection] = []
    if text[: headings[0].start].strip():
        sections.append(BriefSection(heading=None, char_start=0, char_end=headings[0].start))
    for n, heading in enumerate(headings):
        end = headings[n + 1].start if n + 1 < len(headings) else len(text)
        sections.append(BriefSection(heading=heading.title, char_start=heading.start, char_end=end))
    return sections


def _brief_out(brief: Brief) -> BriefOut:
    return BriefOut(
        id=brief.id,
        version_no=brief.version_no,
        status=brief.status,
        source_filename=brief.source_filename,
        uploaded_at=brief.uploaded_at,
        text=brief.source_text,
        sections=brief_sections(brief.source_text),
        download_url=f"/api/files/brief/{brief.id}" if brief.storage_key else None,
    )


async def brief_view(s: Scope, campaign_id: uuid.UUID) -> BriefView:
    if s.user.role == "lecturer":
        campaign = await load_campaign(s, campaign_id)
        require_lecturer(s, campaign)
    else:
        campaign = await require_participant(s, campaign_id)
    brief = await current_brief(s.session, campaign.id)
    if brief is not None:
        await s.session.refresh(brief)
    can_edit = s.user.role == "lecturer" and campaign.status in [str(state) for state in BRIEF_EDIT_STATES]
    return BriefView(campaign_id=campaign.id, can_edit=can_edit, brief=_brief_out(brief) if brief else None)


async def upload_brief(s: Scope, campaign_id: uuid.UUID, file: UploadedFile) -> BriefView:
    campaign = await _lecturer_campaign(s, campaign_id, "replace the brief", BRIEF_EDIT_STATES)
    data, filename, mime = await read_upload(file, max_mb=settings.max_upload_mb_document, allowed=DOCUMENT_EXTS, what="brief")
    brief = await ingest.ingest_brief_upload(
        s.session, campaign=campaign, data=data, filename=filename, mime=mime, uploaded_by=s.user.id
    )
    await _audit(s, campaign, "brief.uploaded", "brief", brief.id, {"version_no": brief.version_no, "filename": filename})
    await s.session.flush()
    return await brief_view(s, campaign.id)


__all__ = [
    "BRIEF_EDIT_STATES",
    "RUBRIC_EDIT_STATES",
    "brief_sections",
    "brief_view",
    "confirm",
    "confirmed_rubric",
    "current_brief",
    "current_rubric",
    "reparse_rubric",
    "rubric_view",
    "update_criteria",
    "upload_brief",
    "upload_rubric",
]
