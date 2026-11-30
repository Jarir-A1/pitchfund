"""Who is calling, and the database scope bound to them: the two small types every service
receives. They are independent of the web framework, so services, background jobs and
tests use them the same way (the Flask layer builds them in app/web/scope.py).

    async def invest(s: Scope, campaign_id, team_id, amount): ...
        s.session  the request's database transaction (row-level security context applied)
        s.ctx      the SecurityContext of that transaction
        s.user     the signed-in user (None only in the anonymous scope)
        s.ip       the client's network address, for the audit log

Rules for every service author
  * NEVER hold the scope's transaction open across a call to a language model or another
    slow network service. Such views take the signed-in `CurrentUser` instead and open short
    `user_session(...)` blocks around the slow call.
  * Call `await s.session.flush()` before returning when you inserted or updated rows, so a
    database trigger error surfaces inside the request and becomes a proper JSON error.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SecurityContext


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    role: str
    email: str
    full_name: str
    session_id: uuid.UUID


@dataclass
class Scope:
    session: AsyncSession
    ctx: SecurityContext
    user: CurrentUser
    ip: str | None
    # Coroutines to run only after the transaction COMMITS, so a rolled-back action never
    # announces something that did not happen. Emails do not need this: they are written to
    # the durable outbox inside the transaction itself (app/core/email.py).
    after_commit: list[Callable[[], Awaitable[object]]] = field(default_factory=list)

    def on_commit(self, fn: Callable[[], Awaitable[object]]) -> None:
        self.after_commit.append(fn)
