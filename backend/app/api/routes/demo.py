"""/api/demo - one-click demo sign-in, account switching and "reset demo data".

Everything here exists only while DEMO_MODE is on; otherwise every route answers 404, as
if it did not exist (the router-level dependency runs before any sign-in check). Only
seeded accounts that carry a `demo_key` can be used, so a real lecturer's or student's
account can never be entered this way.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select

from app.api.deps import CurrentUser, Scope, anonymous_scope, client_ip, current_user, scoped
from app.config import settings
from app.core import audit
from app.core.errors import Forbidden, NotFound
from app.db.models import User
from app.db.session import SecurityContext, tenant_session
from app.schemas.auth import (
    DemoAccountsOut,
    DemoKeyIn,
    DemoResetOut,
    DemoSwitchOut,
    LoginOut,
    UserOut,
)
from app.services import auth as auth_service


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

    from app.seed import seed  # imported here: the seed module is heavy and only needed now

    await seed.reset_demo()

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
