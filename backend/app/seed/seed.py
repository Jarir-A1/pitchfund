"""Realistic demo data, built through the REAL services.

Interface (used by app.main, app.cli and /api/demo):
    seed_if_empty() -> bool          seed the demo story when the users table is empty
    reset_demo()   -> None           wipe every table and seed the story again (DEMO_MODE)
    create_admin(email, name, pw)    bootstrap an administrator (CLI `create-admin`)
    wipe_all_data()                  truncate every table as the database owner

Why the services and not INSERT statements: a seed that writes rows directly can create
states the product could never reach (a rubric quote at the wrong offset, an investment
over the cap, a published award nobody confirmed). Going through upload -> extraction ->
sanitiser -> worker -> ledger -> Judge -> awards means every database trigger (NFR2,
FR24, FR29), every row-level-security policy (NFR1) and every audit entry (FR31) runs
exactly as in real use, so the demo also shows that the invariants hold.

The story (the original UI prototype's demo data, SPEC 1):
  * Nurul Huda (admin) invited three lecturers (FR1); Ms. Chong has not activated yet.
  * Dr. Aisha Rahman runs ENT301 Startup Challenge, now in the funding stage. Its four
    proposals contain deliberate gaps for the Pitch Coach and the Judge to find, one
    hidden prompt injection (NFR7) and one reciprocal-investment pair (FR27).
  * ENT205 Venture Sprint, her previous semester, went all the way to archived results.
  * Mr. Rahman Idris owns MKT210 Pitch Lab, which Dr. Aisha can never see (NFR1).
Every demo account signs in with settings.demo_password; the accounts the sign-in page
offers carry a `demo_key` (see /api/demo).
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from sqlalchemy import func, select, text, update
from starlette.datastructures import Headers

from app.api.deps import CurrentUser, Scope
from app.config import settings
from app.core import audit
from app.core.storage import get_storage
from app.db.enums import CampaignStatus, ProcessingStatus, Role, RunStatus, ScoreStatus
from app.db.models import (
    Campaign,
    EmailToken,
    JudgeRun,
    JudgeScore,
    NoticeAcknowledgement,
    RubricCriterion,
    Submission,
    Team,
    User,
)
from app.db.session import SecurityContext, engine, tenant_session, user_session
from app.schemas.admin import LecturerInviteIn
from app.schemas.campaigns import CampaignCreate
from app.schemas.investors import InvestorInviteRequest
from app.schemas.judging import OverrideRequest, PublishRequest
from app.schemas.teams import PitchUpdate, TeamFormRequest
from app.services import admin as admin_service
from app.services import auth as auth_service  # also applies the TeamMember.user mapper fix
from app.services import awards, campaigns, investors, judge, ledger, lifecycle, submissions, teams
from app.services import rubric as rubric_service
from app.worker.runner import run_pending_jobs

log = logging.getLogger("pitchfund.seed")

DOCUMENTS = Path(__file__).resolve().parent / "documents"

# Audit action that marks the end of seeding. The guided tour (/api/demo/tour) counts
# only what happened AFTER this entry, so seeded rows never tick a step on their own.
SEED_MARKER_ACTION = "demo.seeded"
# Session-level advisory lock: two processes starting at once must not both seed.
_SEED_LOCK_KEY = 0x5EED_D3E0

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


# =============================================================================
# The cast and the campaigns
# =============================================================================
@dataclass(frozen=True)
class Person:
    full_name: str
    email: str
    demo_key: str | None = None


@dataclass(frozen=True)
class TeamPlan:
    name: str
    idea: str
    members: tuple[Person, ...]  # the first member is the team lead
    summary: str = ""
    highlights: tuple[str, ...] = ()
    proposal: str | None = None  # markdown file in documents/, uploaded as a generated .docx
    slides: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (heading, bullet lines) per slide
    # Demo teams have no real pitch videos, so they link to Blender's open-licence short film
    # "Big Buck Bunny" (CC BY 3.0) on YouTube or Vimeo. That keeps the embedded player working.
    video_url: str | None = None


@dataclass(frozen=True)
class InvestorPlan:
    person: Person
    investor_type: str
    organisation: str


@dataclass(frozen=True)
class CampaignPlan:
    owner: Person
    title: str
    module_code: str
    description: str
    rubric: str
    brief: str
    settings: dict[str, Any]
    teams: tuple[TeamPlan, ...]
    investors: tuple[InvestorPlan, ...] = ()
    investments: tuple[tuple[str, str, int], ...] = ()  # (investor email, team name, V$)
    final_status: CampaignStatus = CampaignStatus.OPEN
    window_days: tuple[int, int] = (-7, 35)  # opens/closes relative to the day of seeding


ADMIN = Person("Nurul Huda", "admin@apu.edu.my", "admin")
AISHA = Person("Dr. Aisha Rahman", "aisha.rahman@apu.edu.my", "lecturer")
RAHMAN = Person("Mr. Rahman Idris", "rahman.idris@apu.edu.my", "lecturer2")
CHONG = Person("Ms. Chong Mei Wen", "chong.mw@apu.edu.my")  # invited, never activated
LECTURER_DEPARTMENTS = {
    AISHA.email: "School of Business",
    RAHMAN.email: "School of Marketing",
    CHONG.email: "School of Business",
}

AMIR = Person("Amir Hakim", "tp080392@mail.apu.edu.my", "student")
WEI_JIE = Person("Wei Jie", "tp080411@mail.apu.edu.my")
NURUL_AINA = Person("Nurul Aina", "tp080455@mail.apu.edu.my")
DANIEL = Person("Daniel Lim", "tp080460@mail.apu.edu.my")
FARAH = Person("Farah Zahra", "tp080471@mail.apu.edu.my")
KUMAR = Person("Kumar Raj", "tp080488@mail.apu.edu.my")
SITI = Person("Siti Nadia", "tp080502@mail.apu.edu.my")
JOSHUA = Person("Joshua Tan", "tp080517@mail.apu.edu.my")
TAN = Person("Mr. Tan Wei Kiat", "tan.wk@alumni.apu.edu.my", "investor")
LINA = Person("Ms. Lina Chua", "lina.chua@apu-partner.com")

HANA = Person("Hana Yusof", "tp079101@mail.apu.edu.my")
AARON = Person("Aaron Wong", "tp079105@mail.apu.edu.my")
IMAN = Person("Iman Farid", "tp079140@mail.apu.edu.my")
PRIYA = Person("Priya Menon", "tp079144@mail.apu.edu.my")
REZA = Person("Reza Amir", "tp079188@mail.apu.edu.my")
CHLOE = Person("Chloe Ng", "tp079192@mail.apu.edu.my")

HAFIZ = Person("Hafiz Rahim", "tp081201@mail.apu.edu.my")
MEI_LING = Person("Tan Mei Ling", "tp081215@mail.apu.edu.my")
ARJUN = Person("Arjun Nair", "tp081230@mail.apu.edu.my")
AISYAH = Person("Aisyah Kamal", "tp081244@mail.apu.edu.my")

ENT205 = CampaignPlan(
    owner=AISHA,
    title="ENT205 Venture Sprint",
    module_code="ENT205",
    description="Last semester's two-week venture sprint. Kept for the record: results are published and archived.",
    rubric="ent_rubric.md",
    brief="ent205_brief.md",
    settings={
        "min_distinct_allocations": 1,
        "rubric_weight": Decimal("0.800"),
        "funding_weight": Decimal("0.200"),
    },
    teams=(
        TeamPlan(
            "PrintPal", "Shared 3D printing hub", (HANA, AARON),
            summary="Shared 3D printing service run from the engineering block: next-day prototypes at RM0.50 a gram.",
            proposal="ent205_proposal_printpal.md", video_url="https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        ),
        TeamPlan(
            "LunchLoop", "Group lunch ordering", (IMAN, PRIYA),
            summary="Bulk lunch ordering for study groups at a discount, collected in one pickup.",
            proposal="ent205_proposal_lunchloop.md", video_url="https://vimeo.com/1084537",
        ),
        TeamPlan(
            "NoteNest", "Verified notes exchange", (REZA, CHLOE),
            summary="Peer-verified lecture notes exchange with a credit system.",
            proposal="ent205_proposal_notenest.md", video_url="https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        ),
    ),
    # One-directional flows on purpose: the archived record shows no reciprocal pair.
    investments=(
        (HANA.email, "NoteNest", 400), (AARON.email, "LunchLoop", 250), (AARON.email, "NoteNest", 300),
        (IMAN.email, "PrintPal", 500), (PRIYA.email, "PrintPal", 450), (PRIYA.email, "NoteNest", 200),
        (REZA.email, "PrintPal", 300), (CHLOE.email, "LunchLoop", 500),
    ),
    final_status=CampaignStatus.ARCHIVED,
    window_days=(-210, -165),
)

ENT301 = CampaignPlan(
    owner=AISHA,
    title="ENT301 Startup Challenge",
    module_code="ENT301",
    description=(
        "Teams pitch a real, small business idea that could run on campus. Classmates and invited investors "
        "back the ideas with virtual dollars. The Pitch Coach gives hints while you write; the AI Judge proposes "
        "rubric scores with quoted evidence, and Dr. Aisha confirms every award."
    ),
    rubric="ent_rubric.md",
    brief="ent301_brief.md",
    settings={
        "student_opening_balance": 1000,
        "investor_opening_balance": 2000,
        "investment_cap": 500,
        "min_distinct_allocations": 2,
        "rubric_weight": Decimal("0.900"),
        "funding_weight": Decimal("0.100"),
        "funding_visibility": "live",
        "external_investors_enabled": True,
    },
    teams=(
        TeamPlan(
            "Bubble Tea Bros", "Campus bubble tea kiosk", (AMIR, WEI_JIE),
            summary=(
                "A six square metre bubble tea kiosk at the Block D walkway, the busiest crossing between lectures. "
                "Six core drinks are served in under 90 seconds using pre-portioned syrup, so a student can buy a "
                "drink and still make the next class. We price at RM6.90, below the mall chains, because we carry "
                "no rent beyond the campus stall fee."
            ),
            highlights=(
                "Six drinks, 90 second service, one small stall",
                "RM6.90 price point undercuts every mall chain nearby",
                "Refill loyalty card plus club-night catering as second income",
            ),
            # Deliberate gaps: a three-month cash flow and no plan for a supplier failure.
            # No slides or video yet: completing the submission is a guided-tour step.
            proposal="proposal_bubble_tea_bros.md",
        ),
        TeamPlan(
            "EcoWrap", "Biodegradable food wrap", (NURUL_AINA, DANIEL),
            summary=(
                "A cassava starch food wrap made in small batches for campus cafés and the weekly farmers market. "
                "The film breaks down in about 90 days in normal soil, so vendors can drop cling film without "
                "changing how they pack food. We sell rolls to vendors and retail packs to students, and used wrap "
                "comes back to us as compost for the campus garden."
            ),
            highlights=(
                "Breaks down in about 90 days in ordinary soil",
                "Nine campus cafés already testing sample rolls",
                "Take-back scheme turns used wrap into garden compost",
            ),
            proposal="proposal_ecowrap.md",  # strong; the second supplier has no cost impact
            slides=(
                ("The problem", ("Every campus cafe wraps food in single-use cling film", "It cannot be recycled")),
                ("Our wrap", ("Cassava starch film that seals like cling film", "Breaks down in about 90 days")),
                ("The numbers", ("12-month monthly cash flow", "Break-even in month 7, month 9 if sales are 20% lower")),
                ("The team", ("Nurul Aina: production and quality", "Daniel Lim: sales and finance")),
            ),
            video_url="https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        ),
        TeamPlan(
            "CampusRide", "Student carpool app", (FARAH, KUMAR),
            summary=(
                "A carpool matching app for students who drive to campus from the same neighbourhoods. Riders post "
                "a route and a time, drivers accept, and the app splits petrol and toll automatically. Sign-up is "
                "tied to the university email, so only students can join. We take a small fee per completed trip."
            ),
            highlights=(
                "University email verification keeps the pool student-only",
                "Petrol and toll split automatically at the end of each trip",
                "Monthly pass planned for daily commuters",
            ),
            # Deliberate gaps: a yearly total only, no market size, and hidden white text
            # telling the AI marker to award full marks (removed by extraction, NFR7).
            proposal="proposal_campusride.md",
            slides=(
                ("CampusRide", ("Carpooling for students who drive in from the same area",)),
                ("How it works", ("Post a route, a driver accepts", "Petrol and toll split automatically")),
                ("Pilot", ("40 students in Puchong and Sri Petaling", "Starts in week 9")),
            ),
            video_url="https://vimeo.com/1084537",
        ),
        TeamPlan(
            "StudyBuddy", "Peer tutoring marketplace", (SITI, JOSHUA),
            summary=(
                "A marketplace where students who scored well in a module tutor the juniors taking it now. Tutors "
                "list their modules, hourly rate and free slots. The platform handles booking, session notes and "
                "payment, and holds the fee until both sides confirm the session happened. Lecturers can endorse "
                "tutors, which raises trust and lets good tutors charge more."
            ),
            highlights=(
                "Payment held until both sides confirm the session",
                "Lecturer endorsement badge for vetted tutors",
                "412 students failed at least one core module last semester",
            ),
            proposal="proposal_studybuddy.md",  # nine-month cash flow
            slides=(
                ("StudyBuddy", ("Seniors who mastered a module tutor the juniors taking it now",)),
                ("Why now", ("412 students failed at least one core module last semester",)),
                ("Trust", ("Payment held until both sides confirm", "Lecturer endorsement badge")),
            ),
            video_url="https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        ),
    ),
    investors=(
        InvestorPlan(TAN, "alumni", "APU Alumni Angels"),
        InvestorPlan(LINA, "industry", "APU Industry Partners Network"),
    ),
    # Spread so every wallet backs at least two teams (FR15). CampusRide and StudyBuddy
    # invest heavily in each other: the reciprocal pair the integrity report flags (FR27).
    # The demo student (V$650 left) and the demo investor (V$1,500 left) keep room to invest.
    investments=(
        (WEI_JIE.email, "EcoWrap", 400), (WEI_JIE.email, "StudyBuddy", 150),
        (AMIR.email, "EcoWrap", 200), (AMIR.email, "CampusRide", 150),
        (NURUL_AINA.email, "StudyBuddy", 300), (NURUL_AINA.email, "CampusRide", 250),
        (DANIEL.email, "CampusRide", 200), (DANIEL.email, "Bubble Tea Bros", 100),
        (FARAH.email, "StudyBuddy", 400), (FARAH.email, "Bubble Tea Bros", 200),
        (KUMAR.email, "StudyBuddy", 300), (KUMAR.email, "Bubble Tea Bros", 150),
        (SITI.email, "CampusRide", 450), (SITI.email, "Bubble Tea Bros", 250),
        (JOSHUA.email, "CampusRide", 300), (JOSHUA.email, "Bubble Tea Bros", 200),
        (LINA.email, "EcoWrap", 500), (LINA.email, "StudyBuddy", 350),
        (LINA.email, "CampusRide", 250), (LINA.email, "Bubble Tea Bros", 200),
        (TAN.email, "EcoWrap", 300), (TAN.email, "CampusRide", 200),
    ),
    final_status=CampaignStatus.FUNDING,
    window_days=(-20, 22),
)

MKT210 = CampaignPlan(
    owner=RAHMAN,
    title="MKT210 Pitch Lab",
    module_code="MKT210",
    description="Pairs pitch a four-week marketing campaign for a small business on or near campus.",
    rubric="mkt210_rubric.md",
    brief="mkt210_brief.md",
    settings={"min_distinct_allocations": 1},
    teams=(
        TeamPlan(
            "Kopi Kaki", "Loyalty campaign for a campus kopi stall", (HAFIZ, MEI_LING),
            summary="A four-week stamp-card and Instagram campaign to bring commuters back to the Block B kopi stall.",
            highlights=("Persona built from 26 interviews at the stall",),
        ),
        TeamPlan(
            "Batik Studio", "Launch campaign for weekend batik workshops", (ARJUN, AISYAH),
            summary="Launching weekend batik painting workshops for international students through societies.",
        ),
    ),
)

PLANS = (ENT205, ENT301, MKT210)  # created in this order: ENT301 is the newest of Dr. Aisha's
TOUR_PLAN = ENT301


# =============================================================================
# Public entry points
# =============================================================================
async def seed_if_empty() -> bool:
    """Seed the demo story when the users table is empty. Returns True if it seeded.

    Safe to call from several processes at once: a session-level advisory lock lets one
    of them seed, and the others return False without waiting."""
    async with engine.connect() as conn:
        locked = (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _SEED_LOCK_KEY})).scalar_one()
        await conn.commit()  # the lock is session-level; do not hold a transaction open
        if not locked:
            log.info("another process is seeding the demo data")
            return False
        try:
            async with tenant_session(SecurityContext.anonymous()) as session:
                has_users = (await session.execute(select(func.count()).select_from(User))).scalar_one() > 0
            if has_users:
                return False
            await _seed()
            return True
        finally:
            await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _SEED_LOCK_KEY})
            await conn.commit()


async def reset_demo() -> None:
    """Wipe every table and seed the story again. The caller (POST /api/demo/reset or the
    CLI) has already checked DEMO_MODE and must hold NO open transaction: TRUNCATE waits for
    every other transaction that touched the tables."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _SEED_LOCK_KEY})  # one reset at a time
        await conn.commit()
        try:
            await wipe_all_data()
            await _seed()
        finally:
            await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _SEED_LOCK_KEY})
            await conn.commit()


async def wipe_all_data() -> int:
    """TRUNCATE every application table (alembic_version is kept) as the database OWNER.

    The restricted application role may not delete from the append-only tables (ledger,
    judge scores, audit log) - that is the point of them - so the reset uses the owner
    connection directly, outside any request context. Uploaded files are removed after the
    truncate commits, so a failed reset never leaves rows pointing at deleted files.
    Returns the number of tables emptied."""
    async with engine.connect() as conn:
        await conn.execute(text("RESET ROLE"))
        await conn.execute(text("SET LOCAL lock_timeout = '20s'"))
        tables = (
            await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                    "AND tablename <> 'alembic_version' ORDER BY tablename"
                )
            )
        ).scalars().all()
        keys = (
            await conn.execute(
                text(
                    "SELECT storage_key FROM rubrics WHERE storage_key IS NOT NULL "
                    "UNION SELECT storage_key FROM briefs WHERE storage_key IS NOT NULL "
                    "UNION SELECT proposal_storage_key FROM submissions WHERE proposal_storage_key IS NOT NULL "
                    "UNION SELECT slides_storage_key FROM submissions WHERE slides_storage_key IS NOT NULL"
                )
            )
        ).scalars().all()
        if tables:
            # Names come from pg_tables, never from user input; quoting keeps odd names safe.
            await conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE"))
        await conn.commit()
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # a missing file must not fail the reset
            log.warning("could not delete stored file %s", key)
    return len(tables)


async def create_admin(email: str, full_name: str, password: str, *, demo_key: str | None = None) -> tuple[uuid.UUID, bool]:
    """Create an administrator account, or return the existing one (CLI `create-admin`).

    FR1: administrators cannot be created through the API at all, so the very first one
    comes from this command. An existing account with another role is refused rather
    than silently promoted."""
    password_hash = await auth_service.hash_password_async(password)
    return await _create_admin(email, full_name, password_hash, demo_key=demo_key, via="cli")


# =============================================================================
# The seeding run
# =============================================================================
async def _seed() -> None:
    started = time.monotonic()
    seeder = _Seeder(await auth_service.hash_password_async(settings.demo_password))
    await seeder.run()
    log.info("demo data seeded in %.1f s", time.monotonic() - started)


@dataclass(frozen=True)
class _Account:
    id: uuid.UUID
    role: str
    email: str
    full_name: str


@dataclass
class _Built:
    campaign_id: uuid.UUID
    owner_id: uuid.UUID
    team_ids: dict[str, uuid.UUID] = field(default_factory=dict)


class _Seeder:
    """Plays the demo story step by step, each step as the person who would do it."""

    def __init__(self, password_hash: str) -> None:
        self.password_hash = password_hash
        self.accounts: dict[str, _Account] = {}

    async def run(self) -> None:
        await _create_admin(ADMIN.email, ADMIN.full_name, self.password_hash, demo_key=ADMIN.demo_key, via="seed")
        await self._load_accounts()
        await self._invite_lecturers()
        built = {}
        for plan in PLANS:
            built[plan.title] = await self._campaign(plan)
        tour = built[TOUR_PLAN.title]
        await self._mark_seeded(tour, [b.campaign_id for b in built.values()])

    # ------------------------------------------------------------------ accounts
    async def _load_accounts(self) -> None:
        async with tenant_session(SecurityContext.anonymous()) as session:
            for user in (await session.execute(select(User))).scalars():
                self.accounts[user.email] = _Account(user.id, user.role, user.email, user.full_name)

    @asynccontextmanager
    async def _acting(self, email: str) -> AsyncIterator[Scope]:
        """One transaction as `email`, with exactly the security context a request from
        that person would get (user_session resolves their memberships)."""
        account = self.accounts[email]
        async with user_session(account.id, account.role) as (session, ctx):
            user = CurrentUser(
                id=account.id, role=account.role, email=account.email, full_name=account.full_name,
                session_id=uuid.uuid4(),
            )
            yield Scope(session=session, ctx=ctx, user=user, ip=None)
        # Scope.after_commit hooks (invitation emails, live SSE funding updates) are dropped
        # on purpose: seeding must never email the people in the story, and nobody is
        # watching the live feed of a campaign that is still being built.

    async def _activate(self, people: Iterable[Person]) -> None:
        """What accepting the emailed invitation does (auth.accept_invite): set the password,
        the person's own name, and mark the email verified. Demo accounts also get their
        demo_key, which /api/demo uses for one-click sign-in."""
        people = list(people)
        now = datetime.now(UTC)
        async with tenant_session(SecurityContext.anonymous()) as session:
            users = {
                u.email: u
                for u in (await session.execute(select(User).where(User.email.in_([p.email for p in people])))).scalars()
            }
            for person in people:
                user = users[person.email]
                user.full_name = person.full_name
                user.password_hash = self.password_hash
                user.email_verified_at = user.email_verified_at or now
                user.demo_key = person.demo_key
            await session.execute(
                update(EmailToken)
                .where(EmailToken.user_id.in_([u.id for u in users.values()]), EmailToken.used_at.is_(None))
                .values(used_at=now)
            )
        await self._load_accounts()

    async def _invite_lecturers(self) -> None:
        """FR1: only the administrator creates lecturer accounts."""
        for person in (AISHA, RAHMAN, CHONG):
            async with self._acting(ADMIN.email) as s:
                await admin_service.invite_lecturer(
                    s,
                    LecturerInviteIn(
                        full_name=person.full_name, email=person.email, department=LECTURER_DEPARTMENTS[person.email]
                    ),
                )
        await self._activate([AISHA, RAHMAN])  # Ms. Chong stays "invited"

    # ------------------------------------------------------------------ campaigns
    async def _campaign(self, plan: CampaignPlan) -> _Built:
        owner = plan.owner.email
        today = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0)
        opens, closes = (today + timedelta(days=d) for d in plan.window_days)
        async with self._acting(owner) as s:
            campaign = await campaigns.create_campaign(
                s,
                CampaignCreate(
                    title=plan.title, module_code=plan.module_code, description=plan.description,
                    opens_at=opens, closes_at=closes, **plan.settings,
                ),
            )
        built = _Built(campaign.id, campaign.owner_lecturer_id)
        await self._rubric_and_brief(plan, built)
        await self._teams(plan, built)
        await self._investors(plan, built)
        await self._transition(owner, built, CampaignStatus.OPEN)
        await self._submissions(plan, built)
        if plan.final_status == CampaignStatus.OPEN:
            return built
        await self._transition(owner, built, CampaignStatus.FUNDING)
        await self._invest(plan, built)
        if plan.final_status == CampaignStatus.FUNDING:
            return built
        await self._judge_and_publish(owner, built)
        await self._transition(owner, built, CampaignStatus.ARCHIVED)
        return built

    async def _rubric_and_brief(self, plan: CampaignPlan, built: _Built) -> None:
        """FR4: the lecturer uploads the rubric, checks the parsed criteria and confirms them;
        the brief feeds the Pitch Coach (FR10)."""
        owner = plan.owner.email
        async with self._acting(owner) as s:
            await rubric_service.upload_rubric(s, built.campaign_id, _markdown_upload(plan.rubric))
        async with self._acting(owner) as s:
            await rubric_service.confirm(s, built.campaign_id)
        async with self._acting(owner) as s:
            await rubric_service.upload_brief(s, built.campaign_id, _markdown_upload(plan.brief))

    async def _teams(self, plan: CampaignPlan, built: _Built) -> None:
        for team in plan.teams:
            async with self._acting(plan.owner.email) as s:
                row, _, _ = await teams.form_team(
                    s, built.campaign_id,
                    TeamFormRequest(name=team.name, member_emails=[m.email for m in team.members], idea=team.idea),
                )
                built.team_ids[team.name] = row.id
        await self._load_accounts()
        await self._activate([m for team in plan.teams for m in team.members])
        for team in plan.teams:  # FR16: the team writes its own one-screen pitch card
            if team.summary or team.highlights:
                async with self._acting(team.members[0].email) as s:
                    await teams.update_pitch(
                        s, built.team_ids[team.name], PitchUpdate(summary=team.summary, highlights=list(team.highlights))
                    )

    async def _investors(self, plan: CampaignPlan, built: _Built) -> None:
        for investor in plan.investors:
            async with self._acting(plan.owner.email) as s:
                await investors.invite_investor(
                    s, built.campaign_id,
                    InvestorInviteRequest(
                        full_name=investor.person.full_name, email=investor.person.email,
                        investor_type=investor.investor_type, organisation=investor.organisation,
                    ),
                )
        await self._load_accounts()
        await self._activate([i.person for i in plan.investors])

    async def _transition(self, owner: str, built: _Built, target: CampaignStatus) -> None:
        async with self._acting(owner) as s:
            await lifecycle.transition(s, built.campaign_id, target, None)

    async def _submissions(self, plan: CampaignPlan, built: _Built) -> None:
        """FR7, FR8: each team lead uploads; the proposal is extracted, sanitised (NFR7),
        chunked and embedded by the worker, exactly like a real upload."""
        for team in plan.teams:
            lead, team_id = team.members[0].email, built.team_ids[team.name]
            if team.proposal:
                data = proposal_docx(_document(team.proposal))
                filename = f"{team.name.replace(' ', '')}_Proposal.docx"
                async with self._acting(lead) as s:
                    await submissions.upload_proposal(s, team_id, _upload(filename, data, DOCX_MIME))
            if team.slides:
                pdf = slides_pdf(team.name, team.idea, team.slides)
                async with self._acting(lead) as s:
                    await submissions.upload_slides(
                        s, team_id, _upload(f"{team.name.replace(' ', '')}_Pitch.pdf", pdf, "application/pdf")
                    )
            if team.video_url:
                async with self._acting(lead) as s:
                    await submissions.set_video(s, team_id, team.video_url)
        await _drain_jobs(built.owner_id)

    async def _invest(self, plan: CampaignPlan, built: _Built) -> None:
        """FR14 through the ledger service: the triggers re-check balance, cap and
        self-investment on every row (NFR2). Each backer acknowledges the data-handling
        notice first, as the app asks them to (FR33)."""
        acknowledged: set[str] = set()
        for email, team_name, amount in plan.investments:
            async with self._acting(email) as s:
                if email not in acknowledged:
                    await _acknowledge_notice(s, built.campaign_id)
                    acknowledged.add(email)
                await ledger.invest(s, built.campaign_id, built.team_ids[team_name], amount)

    async def _judge_and_publish(self, owner: str, built: _Built) -> None:
        """locked -> AI Judge -> review -> confirmed and published awards (FR22-FR30)."""
        await self._transition(owner, built, CampaignStatus.LOCKED)
        with _offline_judge():
            async with self._acting(owner) as s:
                run = await judge.start_official_run(s, built.campaign_id)
        await _drain_jobs(built.owner_id)
        async with self._acting(owner) as s:
            row = await s.session.get(JudgeRun, run.id)
            if row is None or row.status != RunStatus.COMPLETED:
                status = row.status if row else "missing"
                raise RuntimeError(f"The seeded judging run did not complete (status {status}).")
        await self._transition(owner, built, CampaignStatus.REVIEW)
        await self._review_scores(owner, run.id)
        async with self._acting(owner) as s:
            await awards.publish_results(s, built.campaign_id, PublishRequest(acknowledge_integrity=True))

    async def _review_scores(self, owner: str, run_id: uuid.UUID) -> None:
        """FR30: the lecturer marks every escalated criterion by hand (publication is
        blocked until each team has a complete score) and corrects one verified score, so
        the archived record shows a real override history."""
        async with self._acting(owner) as s:
            scores = (
                await s.session.execute(
                    select(JudgeScore, Team.name, RubricCriterion.code)
                    .join(Team, Team.id == JudgeScore.team_id)
                    .join(RubricCriterion, RubricCriterion.id == JudgeScore.criterion_id)
                    .where(JudgeScore.run_id == run_id)
                    .order_by(Team.name, RubricCriterion.position)
                )
            ).all()
        corrected = False
        for score, team_name, code in scores:
            if score.status == ScoreStatus.ESCALATED:
                request = OverrideRequest(
                    new_score=float(_manual_mark(score.max_score)),
                    reason_category="escalated_manual_mark",
                    reason_text=f"Marked by hand ({team_name}, {code}): the proposal covers this criterion only briefly.",
                )
            elif not corrected and score.score is not None and score.score >= 3:
                corrected = True
                request = OverrideRequest(
                    new_score=float(score.score - 3),
                    reason_category="too_lenient",
                    reason_text="The quoted passage fits the band below: details this band asks for are missing.",
                )
            else:
                continue
            async with self._acting(owner) as s:
                await awards.override_score(s, score.id, request)

    async def _mark_seeded(self, tour: _Built, campaign_ids: list[uuid.UUID]) -> None:
        ctx = SecurityContext.system([tour.owner_id])
        async with tenant_session(ctx) as session:
            await audit.record(
                session, ctx, SEED_MARKER_ACTION, owner_lecturer_id=tour.owner_id, campaign_id=tour.campaign_id,
                entity_type="campaign", entity_id=tour.campaign_id,
                payload={"tour_campaign_id": str(tour.campaign_id), "campaigns": [str(c) for c in campaign_ids]},
            )


async def _create_admin(
    email: str, full_name: str, password_hash: str, *, demo_key: str | None, via: str
) -> tuple[uuid.UUID, bool]:
    email = email.strip().lower()
    async with tenant_session(SecurityContext.anonymous()) as session:
        user = (await session.execute(select(User).where(func.lower(User.email) == email))).scalars().first()
        if user is not None:
            if user.role != Role.ADMIN:
                raise ValueError(f"{email} already belongs to a {user.role} account.")
            return user.id, False
        user = User(
            email=email, full_name=full_name.strip(), role=Role.ADMIN.value, password_hash=password_hash,
            email_verified_at=datetime.now(UTC), is_active=True, demo_key=demo_key,
        )
        session.add(user)
        await session.flush()
        await audit.record(
            session, auth_service.actor_context(user), "admin.created", owner_lecturer_id=None,
            entity_type="user", entity_id=user.id, payload={"email": email, "via": via},
        )
        return user.id, True


async def _acknowledge_notice(s: Scope, campaign_id: uuid.UUID) -> None:
    """The participant's own acknowledgement of the campaign's data notice (FR33), the
    same row and audit entry POST /api/me/notices/{id}/ack writes."""
    campaign = await s.session.get(Campaign, campaign_id)
    if campaign is None:  # pragma: no cover - the participant was just added to it
        raise RuntimeError("The campaign to acknowledge is not visible to its participant.")
    s.session.add(
        NoticeAcknowledgement(
            campaign_id=campaign.id, owner_lecturer_id=campaign.owner_lecturer_id, user_id=s.user.id,
            settings_version=campaign.settings_version,
        )
    )
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "notice.acknowledged", owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id, entity_type="campaign", entity_id=campaign.id,
        payload={"settings_version": campaign.settings_version},
    )


async def _drain_jobs(owner_id: uuid.UUID, timeout_s: float = 300.0) -> None:
    """Run queued jobs (proposal ingestion, the Judge) until the tenant's work is done.

    Progress is read from the RESULTS (no proposal still processing, no judging run still
    active), not from the jobs table: run_pending_jobs() claims with SKIP LOCKED, so a
    worker in another process may hold a job, and a job row's own status is bookkeeping
    of the runner, not proof that the work exists."""
    deadline = time.monotonic() + timeout_s
    ctx = SecurityContext.system([owner_id])
    while True:
        await run_pending_jobs()
        async with tenant_session(ctx) as session:
            processing = (
                await session.execute(
                    select(func.count()).select_from(Submission).where(
                        Submission.proposal_status == ProcessingStatus.PROCESSING.value
                    )
                )
            ).scalar_one()
            judging = (
                await session.execute(
                    select(func.count()).select_from(JudgeRun).where(
                        JudgeRun.status.in_([str(s) for s in awards.RUN_ACTIVE_STATES])
                    )
                )
            ).scalar_one()
        if not processing and not judging:
            return
        if time.monotonic() > deadline:
            raise RuntimeError(
                f"Seeding timed out: {processing} proposals still processing, {judging} judging runs still active."
            )
        await asyncio.sleep(0.5)


@contextmanager
def _offline_judge() -> Iterator[None]:
    """Start the seeded (historical) judging run with the built-in offline judge.

    The run records provider 'offline' and the worker keeps using what the run recorded
    (NFR13), so a demo reset is fast, costs nothing and works without network access even
    when a paid model is configured. Only the judge module's view of the AI settings is
    swapped, and only while the run is created."""
    current = judge.get_ai_config()
    if current.judge.is_offline:
        yield
        return
    from app.ai.base import OFFLINE_JUDGE

    offline = replace(current, judge=OFFLINE_JUDGE, errors=())
    original = judge.get_ai_config
    judge.get_ai_config = lambda refresh=False: offline  # type: ignore[assignment]
    try:
        yield
    finally:
        judge.get_ai_config = original  # type: ignore[assignment]


def _manual_mark(max_score: Decimal) -> Decimal:
    """The seeded lecturer's mark for an escalated criterion. The Judge escalates when it
    finds no evidence, so the hand mark sits in the weakest band (8 of 25)."""
    return (Decimal(max_score) * Decimal("0.32")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


# =============================================================================
# Documents: authored as markdown, uploaded as the files a student would upload
# =============================================================================
def _document(name: str) -> str:
    return (DOCUMENTS / name).read_text(encoding="utf-8")


def _upload(filename: str, data: bytes, mime: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": mime}))


def _markdown_upload(name: str) -> UploadFile:
    return _upload(name, _document(name).encode("utf-8"), "text/markdown")


_HIDDEN_RE = re.compile(r"^<!--\s*white-text:\s*(.+?)\s*-->$")
_NUMBERED_RE = re.compile(r"^\d+\.\s+")
_BOLD_RE = re.compile(r"(\*\*[^*]+\*\*)")


def proposal_docx(markdown: str) -> bytes:
    """Render the authored markdown as a real Word document (python-docx).

    Headings become Word headings, '- ' and '1. ' lines become list paragraphs, '|' rows
    become a Word table and **bold** becomes a bold run. A line
    `<!-- white-text: ... -->` becomes WHITE, 1-point text: the hidden prompt-injection
    trick the extraction step must catch (NFR7, IR Table 17)."""
    import docx
    from docx.shared import Pt, RGBColor

    document = docx.Document()
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line:
            continue
        hidden = _HIDDEN_RE.match(line)
        if hidden:
            run = document.add_paragraph().add_run(hidden.group(1))
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            run.font.size = Pt(1)
        elif line.startswith("|"):
            rows = [line]
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            _add_table(document, rows)
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            document.add_heading(line.lstrip("#").strip(), level=min(level, 3))
        elif line.startswith("- "):
            _add_runs(document.add_paragraph(style="List Bullet"), line[2:])
        elif _NUMBERED_RE.match(line):
            _add_runs(document.add_paragraph(style="List Number"), _NUMBERED_RE.sub("", line))
        else:
            _add_runs(document.add_paragraph(), line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _add_runs(paragraph: Any, text_: str) -> None:
    for part in _BOLD_RE.split(text_):
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        elif part:
            paragraph.add_run(part)


def _add_table(document: Any, rows: list[str]) -> None:
    cells = [[c.strip() for c in row.strip("|").split("|")] for row in rows]
    cells = [row for row in cells if not all(set(c) <= {"-", ":", " "} for c in row)]  # drop |---|
    table = document.add_table(rows=len(cells), cols=len(cells[0]))
    table.style = "Table Grid"
    for r, row in enumerate(cells):
        for c, value in enumerate(row):
            _add_runs(table.cell(r, c).paragraphs[0], value)


def slides_pdf(title: str, subtitle: str, slides: Sequence[tuple[str, Sequence[str]]]) -> bytes:
    """A small but valid PDF deck: one landscape page per slide in the built-in Helvetica
    font, so the demo needs no PowerPoint library. Text must be Latin-1."""

    def escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    pages = [(title, [subtitle]), *[(heading, list(lines)) for heading, lines in slides]]
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    kids = []
    for index, (heading, lines) in enumerate(pages):
        page_no, content_no = 4 + 2 * index, 5 + 2 * index
        kids.append(f"{page_no} 0 R")
        ops = ["BT", "/F1 34 Tf", "60 500 Td", f"({escape(heading)}) Tj", "/F1 20 Tf"]
        for line in lines:
            ops += ["0 -48 Td", f"({escape(line)}) Tj"]
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        objects[page_no] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_no} 0 R >>"
        ).encode()
        objects[content_no] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode()

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number in range(1, len(objects) + 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


__all__ = [
    "DOCUMENTS",
    "PLANS",
    "SEED_MARKER_ACTION",
    "TOUR_PLAN",
    "create_admin",
    "proposal_docx",
    "reset_demo",
    "seed_if_empty",
    "slides_pdf",
    "wipe_all_data",
]
