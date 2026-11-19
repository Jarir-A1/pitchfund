"""Operator commands:  uv run python -m app.cli <command>

    create-admin --email E --name N [--password P]
        Create the first administrator (FR1: the API cannot create admins). Without
        --password the command asks for it twice, so it never lands in shell history.
    seed
        Seed the demo story if the database has no users yet (safe to run twice).
    reset-demo --yes
        Wipe EVERY table and seed the demo story again. Refused unless DEMO_MODE is on.
    migrate-check
        Exit with status 1 when the database is not at the latest Alembic migration, so a
        deploy script can stop before starting the API on an old schema.

Exit status: 0 success, 1 the check or command failed, 2 bad usage.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import text

from app.config import settings
from app.core.errors import AppError
from app.db.session import dispose_engine, engine

BACKEND_DIR = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- commands
async def create_admin_command(email: str, name: str, password: str) -> int:
    from app.seed.seed import create_admin
    from app.services.auth import check_new_password

    if not name.strip():
        print("Give the administrator a name with --name.", file=sys.stderr)
        return 2
    try:
        check_new_password(password, email=email)  # same strength rule as every other account
    except AppError as exc:
        print(f"Password refused: {exc.message}", file=sys.stderr)
        return 1
    try:
        user_id, created = await create_admin(email, name, password)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"{'Created' if created else 'Already exists:'} administrator {email.strip().lower()} ({user_id})")
    return 0


async def seed_command() -> int:
    from app.seed.seed import seed_if_empty

    if await seed_if_empty():
        print(f"Demo data seeded. Every demo account uses the password '{settings.demo_password}'.")
    else:
        print("The database already has users (or another process is seeding), so nothing was seeded.")
    return 0


async def reset_demo_command(confirmed: bool) -> int:
    from app.seed.seed import reset_demo

    if not settings.demo_mode:
        print("DEMO_MODE is off: refusing to wipe the database.", file=sys.stderr)
        return 1
    if not confirmed:
        print("This deletes ALL data in the database. Run again with --yes to confirm.", file=sys.stderr)
        return 2
    await reset_demo()
    print("All data was wiped and the demo story seeded again.")
    return 0


async def migrate_check_command() -> int:
    current, heads = await migration_state()
    if current is None:
        print("The database has no migrations applied. Run: uv run alembic upgrade head", file=sys.stderr)
        return 1
    if current not in heads:
        print(f"The database is at {current}, but the latest migration is {', '.join(heads)}. "
              "Run: uv run alembic upgrade head", file=sys.stderr)
        return 1
    print(f"The database is up to date ({current}).")
    return 0


async def migration_state() -> tuple[str | None, list[str]]:
    """(revision the database is at, head revisions in migrations/). Read-only."""
    logging.getLogger("alembic").setLevel(logging.WARNING)  # its plugin start-up lines are noise here
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("path_separator", "os")  # silences a legacy-format warning; read-only use
    heads = list(ScriptDirectory.from_config(config).get_heads())
    async with engine.connect() as conn:
        exists = (await conn.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))).scalar_one()
        current = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar() if exists else None
    return current, heads


# --------------------------------------------------------------------------- entry point
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="PitchFund operator commands.")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="create the first administrator")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    admin.add_argument("--password", help="omit to be asked for it (recommended)")
    sub.add_parser("seed", help="seed the demo story if the database has no users")
    reset = sub.add_parser("reset-demo", help="wipe all data and seed the demo story again (DEMO_MODE only)")
    reset.add_argument("--yes", action="store_true", help="confirm that ALL data will be deleted")
    sub.add_parser("migrate-check", help="exit 1 unless the database is at the latest migration")
    return parser


def _ask_password() -> str | None:
    first = getpass.getpass("Password for the new administrator: ")
    if first != getpass.getpass("Repeat the password: "):
        print("The passwords do not match.", file=sys.stderr)
        return None
    return first


async def run(args: argparse.Namespace) -> int:
    import app.services.auth  # noqa: F401 - applies the TeamMember.user mapper fix before any ORM query

    try:
        if args.command == "create-admin":
            password = args.password if args.password is not None else _ask_password()
            if password is None:
                return 1
            return await create_admin_command(args.email, args.name, password)
        if args.command == "seed":
            return await seed_command()
        if args.command == "reset-demo":
            return await reset_demo_command(args.yes)
        return await migrate_check_command()
    finally:
        await dispose_engine()


def main(argv: Sequence[str] | None = None) -> int:
    from app.logging_setup import setup_logging

    setup_logging()
    return asyncio.run(run(build_parser().parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
