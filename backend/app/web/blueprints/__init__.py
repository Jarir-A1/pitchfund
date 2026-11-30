"""One blueprint per area of the API, all under /api (the order is the order of the docs)."""

from __future__ import annotations

from app.web.blueprints import (
    admin,
    audit,
    auth,
    campaigns,
    coach,
    evaluation,
    files,
    integrity,
    investors,
    judging,
    me,
    pitches,
    pulse,
    results,
    rubric,
    submissions,
    system,
    teams,
    wallets,
)

BLUEPRINTS = tuple(
    module.bp
    for module in (
        system, auth, me, admin, campaigns, rubric, teams, submissions, wallets, pitches,
        investors, coach, judging, results, evaluation, integrity, audit, pulse, files,
    )
)
