"""/api/demo - one-click demo sign-in, account switching, "reset demo data" and the guided tour.

Everything here exists only while DEMO_MODE is on; otherwise every route answers 404, as
if it did not exist (the router-level dependency runs before any sign-in check). Only
seeded accounts that carry a `demo_key` can be used, so a real lecturer's or student's
account can never be entered this way.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, Scope, anonymous_scope, client_ip, current_user, scoped
from app.config import settings
from app.core import audit
from app.core.errors import AppError, Forbidden, NotFound
from app.db.enums import CampaignStatus, CoachStatus, EntryType, ProcessingStatus, Role, RunPurpose, RunStatus
from app.db.models import (
    AuditLog,
    AuthSession,
    Campaign,
    CoachSession,
    JudgeRun,
    LedgerEntry,
    Submission,
    Team,
    TeamMember,
    User,
    Wallet,
)
from app.db.session import SecurityContext, tenant_session
from app.schemas.auth import (
    DemoAccountsOut,
    DemoKeyIn,
    DemoResetOut,
    DemoSwitchOut,
    LoginOut,
    UserOut,
)
from app.seed.seed import SEED_MARKER_ACTION
from app.services import auth as auth_service

log = logging.getLogger("pitchfund.demo")


def require_demo_mode() -> None:
    if not settings.demo_mode:
        raise NotFound("Demo mode is turned off on this server.", code="DEMO_MODE_OFF")


router = APIRouter(tags=["demo"], dependencies=[Depends(require_demo_mode)])

AnonymousWrite = Annotated[Scope, Depends(anonymous_scope, scope="function")]
UserWrite = Annotated[Scope, Depends(scoped(), scope="function")]


@router.get("/demo/accounts", response_model=DemoAccountsOut, summary="Demo accounts for one-click sign-in")
async def demo_accounts() -> DemoAccountsOut:
    """Seeded accounts with a one-line description each (e.g. the student's team), and the
    demo campaign shown beside the sign-in form. Only accounts that carry a demo_key."""
    return await auth_service.demo_accounts()


@router.post("/demo/login", response_model=LoginOut, summary="Sign in as a seeded demo account")
async def demo_login(body: DemoKeyIn, request: Request, response: Response, s: AnonymousWrite) -> LoginOut:
    auth_service.DEMO_LOGIN_LIMITER.hit(s.ip or "-")
    user = await auth_service.find_demo_user(s.session, body.demo_key)
    issued = await auth_service.sign_in(
        s,
        user,
        remember=False,
        user_agent=request.headers.get("user-agent"),
        previous_token=request.cookies.get(settings.session_cookie_name),
        method="demo",
    )
    await s.session.flush()
    auth_service.set_session_cookie(response, issued)
    return LoginOut(user=UserOut.from_user(user))


@router.post("/demo/switch", response_model=DemoSwitchOut, summary="Switch to another demo account without a password")
async def demo_switch(body: DemoKeyIn, request: Request, response: Response, s: UserWrite) -> DemoSwitchOut:
    """Opens a session for the chosen account that remembers who switched
    (`impersonated_by`) and revokes the current one."""
    user, issued = await auth_service.switch_account(s, body.demo_key, user_agent=request.headers.get("user-agent"))
    await s.session.flush()
    if issued is None:  # already signed in as that account
        return DemoSwitchOut(user=UserOut.from_user(user), impersonating=s.user.impersonated_by is not None)
    auth_service.set_session_cookie(response, issued)
    return DemoSwitchOut(user=UserOut.from_user(user), impersonating=issued.row.impersonated_by is not None)


@router.post("/demo/reset", response_model=DemoResetOut, summary="Wipe and re-seed the demo data (demo accounts only)")
async def demo_reset(
    request: Request, response: Response, user: Annotated[CurrentUser, Depends(current_user)]
) -> DemoResetOut:
    """Restores the seeded demo story, then signs the caller back in as the same demo
    persona (account ids change when the data is re-seeded).

    Holds NO database transaction while the seed runs: the reset truncates tables and
    would otherwise wait for this very request's locks."""
    auth_service.DEMO_RESET_LIMITER.hit(client_ip(request) or "-")
    async with tenant_session(SecurityContext.anonymous()) as session:
        demo_key = (await session.execute(select(User.demo_key).where(User.id == user.id))).scalar_one_or_none()
    if not demo_key:
        raise Forbidden("Only demo accounts can reset the demo data.", code="DEMO_ACCOUNT_REQUIRED")

    from app.seed import seed  # imported here: only needed now, and keeps the import graph simple

    try:
        await seed.reset_demo()
    except AppError:
        raise
    except Exception as exc:  # e.g. another transaction held a table lock for too long
        log.exception("demo reset failed")
        raise AppError(
            "The demo data could not be reset just now. Wait a minute and try again.",
            code="DEMO_RESET_FAILED",
            status_code=503,
        ) from exc

    async with tenant_session(SecurityContext.anonymous()) as session:
        await auth_service.revoke_token(session, request.cookies.get(settings.session_cookie_name))
        target = (
            (await session.execute(select(User).where(User.demo_key == demo_key, User.is_active.is_(True))))
            .scalars()
            .first()
        )
        issued = None
        if target is not None:
            target.last_login_at = auth_service.utcnow()
            issued = await auth_service.open_session(
                session, target, remember=False, ip=client_ip(request), user_agent=request.headers.get("user-agent")
            )
            await audit.record(
                session, auth_service.actor_context(target), "demo.reset", owner_lecturer_id=None,
                entity_type="user", entity_id=target.id, ip=client_ip(request),
            )
    if target is None or issued is None:
        auth_service.clear_session_cookie(response)
        return DemoResetOut(message="The demo data has been reset. Please sign in again.")
    auth_service.set_session_cookie(response, issued)
    return DemoResetOut(message="The demo data has been reset.", user=UserOut.from_user(target))


# =============================================================================
# Guided tour
# =============================================================================
class TourStep(BaseModel):
    id: str
    title: str
    hint: str
    done: bool = Field(description="Computed from real data: the action has actually happened since the demo was seeded.")
    role: str = Field(description="The role that performs this step ('any' = whoever is signed in).")
    demo_key: str | None = Field(None, description="Demo account to switch to before the step (POST /demo/switch).")
    href: str | None = Field(None, description="Frontend page where the step happens.")


class TourOut(BaseModel):
    steps: list[TourStep]
    completed: int
    total: int
    campaign_id: uuid.UUID | None = Field(None, description="The demo campaign the tour walks through (ENT301).")
    campaign_title: str | None = None


@router.get("/demo/tour", response_model=TourOut, summary="Guided tour steps with progress computed from real data")
async def demo_tour(user: Annotated[CurrentUser, Depends(current_user)]) -> TourOut:
    """Twelve steps through the whole product, one real interaction each. A step is done
    only when the database shows that it happened AFTER the demo was seeded (the
    `demo.seeded` audit entry), so the seeded story never ticks a step by itself and a
    demo reset starts the tour again."""
    facts = await _tour_facts()
    steps = _tour_steps(facts)
    return TourOut(
        steps=steps,
        completed=sum(1 for s in steps if s.done),
        total=len(steps),
        campaign_id=facts.campaign.id if facts.campaign else None,
        campaign_title=facts.campaign.title if facts.campaign else None,
    )


DEMO_ADMIN, DEMO_LECTURER, DEMO_STUDENT, DEMO_INVESTOR = "admin", "lecturer", "student", "investor"
_CLOSED_OR_LATER = (CampaignStatus.LOCKED, CampaignStatus.REVIEW, CampaignStatus.PUBLISHED, CampaignStatus.ARCHIVED)


@dataclass
class _TourFacts:
    campaign: Campaign | None = None
    flags: dict[str, bool] | None = None


async def _tour_facts() -> _TourFacts:
    """Read everything the tour needs. Tenant data is read with a SYSTEM context limited
    to the demo lecturer's tenant (the same rule as the sign-in page's showcase), so the
    tour can never reveal anything about a real lecturer's cohort (NFR1)."""
    async with tenant_session(SecurityContext.anonymous()) as session:
        people = {
            u.demo_key: u
            for u in (
                await session.execute(
                    select(User).where(User.demo_key.in_([DEMO_ADMIN, DEMO_LECTURER, DEMO_STUDENT, DEMO_INVESTOR]))
                )
            ).scalars()
        }
    lecturer = people.get(DEMO_LECTURER)
    if lecturer is None or lecturer.role != Role.LECTURER:
        return _TourFacts()
    participants = [p.id for key, p in people.items() if key in (DEMO_STUDENT, DEMO_INVESTOR)]
    student = people.get(DEMO_STUDENT)

    async with tenant_session(SecurityContext.system([lecturer.id])) as session:
        marker = (
            await session.execute(
                select(AuditLog.id, AuditLog.created_at, AuditLog.payload)
                .where(AuditLog.owner_lecturer_id == lecturer.id, AuditLog.action == SEED_MARKER_ACTION)
                .order_by(AuditLog.id.desc())
                .limit(1)
            )
        ).first()
        campaign = await _tour_campaign(session, lecturer.id, marker.payload if marker else None)
        since = _Since(marker.id if marker else 0, marker.created_at if marker else None)
        flags = {
            "admin_adds_lecturer": await _exists(
                session, select(User.id).where(User.role == Role.LECTURER, since.after(User.created_at))
            ),
            "lecturer_creates_campaign": await _exists(
                session,
                select(Campaign.id).where(Campaign.owner_lecturer_id == lecturer.id, since.after(Campaign.created_at)),
            ),
            "lecturer_forms_team": await _exists(
                session, select(Team.id).where(Team.owner_lecturer_id == lecturer.id, since.after(Team.created_at))
            ),
            "lecturer_invites_investor": await _exists(
                session,
                select(AuditLog.id).where(
                    AuditLog.owner_lecturer_id == lecturer.id,
                    AuditLog.action.in_(["investor.invited", "investor.reinstated"]),
                    AuditLog.id > since.audit_id,
                ),
            ),
        }
        flags.update(await _campaign_flags(session, campaign, since, student.id if student else None, participants))
    return _TourFacts(campaign=campaign, flags=flags)


@dataclass(frozen=True)
class _Since:
    """The moment the demo was seeded: the tour counts only what happened after it."""

    audit_id: int
    at: datetime | None  # None = no seed marker (data not seeded): count everything

    def after(self, column: Any) -> Any:
        return column > self.at if self.at is not None else column.is_not(None)

    def is_after(self, value: datetime | None) -> bool:
        return value is not None and (self.at is None or value > self.at)


async def _exists(session: AsyncSession, query: Any) -> bool:
    return bool((await session.execute(select(exists(query)))).scalar())


async def _tour_campaign(session: AsyncSession, lecturer_id: uuid.UUID, payload: dict[str, Any] | None) -> Campaign | None:
    """The campaign the seed named in its marker; without one, the demo lecturer's newest
    campaign that is not archived."""
    raw = (payload or {}).get("tour_campaign_id")
    if raw:
        campaign = await session.get(Campaign, uuid.UUID(str(raw)))
        if campaign is not None:
            return campaign
    return (
        await session.execute(
            select(Campaign)
            .where(Campaign.owner_lecturer_id == lecturer_id, Campaign.status != CampaignStatus.ARCHIVED.value)
            .order_by(Campaign.created_at.desc())
            .limit(1)
        )
    ).scalars().first()


async def _campaign_flags(
    session: AsyncSession,
    campaign: Campaign | None,
    since: _Since,
    student_id: uuid.UUID | None,
    participant_ids: list[uuid.UUID],
) -> dict[str, bool]:
    flags = dict.fromkeys(
        (
            "student_uploads_submission", "student_runs_coach", "invest_in_another_team", "lecturer_locks_campaign",
            "lecturer_runs_judge", "lecturer_publishes_awards", "views_results",
        ),
        False,
    )
    if campaign is None:
        return flags
    team_id = None
    if student_id is not None:
        team_id = (
            await session.execute(
                select(TeamMember.team_id).where(
                    TeamMember.campaign_id == campaign.id, TeamMember.user_id == student_id, TeamMember.removed_at.is_(None)
                )
            )
        ).scalar_one_or_none()
    if team_id is not None:
        current = (
            await session.execute(select(Submission).where(Submission.team_id == team_id, Submission.is_current.is_(True)))
        ).scalars().first()
        # FR7: a COMPLETE submission is all three slots, with a proposal the worker processed.
        flags["student_uploads_submission"] = bool(
            current is not None
            and since.is_after(current.submitted_at)
            and current.proposal_status == ProcessingStatus.READY
            and current.slides_storage_key
            and current.video_url
        )
        flags["student_runs_coach"] = await _exists(
            session,
            select(CoachSession.id).where(
                CoachSession.team_id == team_id,
                CoachSession.status.in_([CoachStatus.COMPLETED.value, CoachStatus.REFUSED.value]),
                since.after(CoachSession.created_at),
            ),
        )
    if participant_ids:
        flags["invest_in_another_team"] = await _exists(
            session,
            select(LedgerEntry.id)
            .join(Wallet, Wallet.id == LedgerEntry.wallet_id)
            .where(
                LedgerEntry.campaign_id == campaign.id,
                LedgerEntry.entry_type == EntryType.INVEST.value,
                Wallet.user_id.in_(participant_ids),
                since.after(LedgerEntry.created_at),
            ),
        )
    flags["lecturer_locks_campaign"] = since.is_after(campaign.locked_at) and campaign.status in _CLOSED_OR_LATER
    flags["lecturer_runs_judge"] = await _exists(
        session,
        select(JudgeRun.id).where(
            JudgeRun.campaign_id == campaign.id,
            JudgeRun.purpose == RunPurpose.OFFICIAL.value,
            JudgeRun.status == RunStatus.COMPLETED.value,
            since.after(JudgeRun.created_at),
        ),
    )
    published = since.is_after(campaign.published_at)
    flags["lecturer_publishes_awards"] = published
    if published and participant_ids:
        # Viewing a page leaves no record, so "viewed the results" is read as: a demo team
        # member or investor was signed in after the results were published.
        flags["views_results"] = await _exists(
            session,
            select(AuthSession.id).where(
                AuthSession.user_id.in_(participant_ids),
                (AuthSession.created_at > campaign.published_at) | (AuthSession.last_seen_at > campaign.published_at),
            ),
        )
    return flags


def _tour_steps(facts: _TourFacts) -> list[TourStep]:
    flags = facts.flags or {}
    cid = facts.campaign.id if facts.campaign else None
    lecturer_page = f"/lecturer/campaigns/{cid}" if cid else "/lecturer"
    student_page = f"/student/c/{cid}" if cid else "/student"
    investor_note = "an invited investor" if not facts.campaign else f"an investor to {facts.campaign.title}"

    def step(id_: str, title: str, hint: str, role: str, href: str | None, done: bool | None = None) -> TourStep:
        demo_key = None if role == "any" else role
        return TourStep(
            id=id_, title=title, hint=hint, role=role, demo_key=demo_key, href=href,
            done=flags.get(id_, False) if done is None else done,
        )

    return [
        step("sign_in", "Sign in", "Use any demo account from the sign-in page. All of them use the demo password.",
             "any", None, done=True),  # the tour itself requires a signed-in user
        step("admin_adds_lecturer", "The admin adds a lecturer",
             "As Nurul Huda, invite a lecturer from Lecturer accounts. Only the admin can create lecturers (FR1).",
             DEMO_ADMIN, "/admin"),
        step("lecturer_creates_campaign", "The lecturer creates a campaign",
             "As Dr. Aisha, create a new campaign from the dashboard. It starts as a draft.",
             DEMO_LECTURER, "/lecturer"),
        step("lecturer_forms_team", "The lecturer forms a team",
             "Open a campaign's Teams tab and form a team from students' university emails.",
             DEMO_LECTURER, f"{lecturer_page}?tab=teams" if cid else lecturer_page),
        step("lecturer_invites_investor", "The lecturer invites an investor",
             f"From the Investors tab, invite {investor_note} with a name and an email.",
             DEMO_LECTURER, f"{lecturer_page}?tab=investors" if cid else lecturer_page),
        step("student_uploads_submission", "The team completes its submission",
             "As Amir (Bubble Tea Bros), add the pitch slides and the video link next to the proposal.",
             DEMO_STUDENT, f"{student_page}/room"),
        step("student_runs_coach", "The team asks the Pitch Coach",
             "Run a review of the proposal. The Coach points out gaps against the rubric but never writes for you.",
             DEMO_STUDENT, f"{student_page}/room?tab=coach"),
        step("invest_in_another_team", "Invest in another team",
             "Back a team whose pitch convinces you. You cannot invest in your own team, and at most V$500 per team.",
             DEMO_STUDENT, f"{student_page}/browse"),
        step("lecturer_locks_campaign", "The lecturer locks the campaign",
             "Close investing and uploads by moving the campaign to Locked.",
             DEMO_LECTURER, lecturer_page),
        step("lecturer_runs_judge", "The lecturer runs the AI Judge",
             "Start the AI Judge. Every score comes with a rubric quote and a proposal quote as evidence.",
             DEMO_LECTURER, f"{lecturer_page}/judging" if cid else lecturer_page),
        step("lecturer_publishes_awards", "The lecturer confirms and publishes the awards",
             "Start the review, mark any escalated criterion, read the integrity report and publish the results.",
             DEMO_LECTURER, f"{lecturer_page}/judging" if cid else lecturer_page),
        step("views_results", "The team or an investor views the results",
             "Switch to Amir or Mr. Tan and open Results to see the podium and the funding totals.",
             DEMO_STUDENT, f"{student_page}/results"),
    ]
