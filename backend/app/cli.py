"""Operator commands:  uv run python -m app.cli <command>   (in Docker: python -m app.cli <command>)

    create-admin --email E --name N [--password P]
        Create an administrator (FR1: the API cannot create admins). Without --password the
        command asks for it twice, so it never lands in the shell history. Running it again
        for the same email does nothing.
    reset-data --yes
        Delete EVERY row in the database and every uploaded file, keeping the schema. Use it
        to start a test round again from a clean state. If BOOTSTRAP_ADMIN_EMAIL and
        BOOTSTRAP_ADMIN_PASSWORD are set, that administrator is created again afterwards.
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
from app.db.session import dispose_engine, get_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- commands
async def create_admin_command(email: str, name: str, password: str) -> int:
    from app.services.auth import check_new_password
    from app.services.bootstrap import create_admin

    if not name.strip():
        print("Give the administrator a name with --name.", file=sys.stderr)
        return 2
    try:
        check_new_password(password, email=email)  # same strength rule as every other account
    except AppError as exc:
        print(f"Password refused: {exc.message}", file=sys.stderr)
        return 1
    try:
        user_id, created = await create_admin(email, name, password, via="cli")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"{'Created' if created else 'Already exists:'} administrator {email.strip().lower()} ({user_id})")
    return 0


async def reset_data_command(confirmed: bool, keep_admins: bool = False) -> int:
    from app.services.bootstrap import admin_count, ensure_bootstrap_admin, wipe_all_data

    if not confirmed:
        print(
            f"This deletes {'every account except the administrators' if keep_admins else 'ALL accounts'}, and all "
            "campaigns, submissions, scores, audit entries and uploaded files.\n"
            "Run again with --yes to confirm.",
            file=sys.stderr,
        )
        return 2
    if settings.is_production:
        print(f"Warning: ENVIRONMENT=production. Wiping the database at {_database_host()}.", file=sys.stderr)
    tables = await wipe_all_data(keep_admins=keep_admins)
    if keep_admins and await admin_count() > 0:
        print(f"All data was deleted except the administrator accounts ({tables} tables emptied).")
        return 0
    print(f"All data was deleted ({tables} tables emptied).")
    status = await ensure_bootstrap_admin()
    if status == "created":
        print(f"The administrator {settings.bootstrap_admin_email} was created again from BOOTSTRAP_ADMIN_*.")
    else:
        print("No administrator exists now. Create one with: python -m app.cli create-admin --email ... --name ...")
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
    async with get_engine().connect() as conn:
        exists = (await conn.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))).scalar_one()
        current = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar() if exists else None
    return current, heads


def _database_host() -> str:
    """Host/database part of DATABASE_URL, without the user name or password."""
    url = settings.database_url
    return url.rsplit("@", 1)[-1].split("?", 1)[0]


# --------------------------------------------------------------------------- entry point
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="PitchFund operator commands.")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="create an administrator account")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    admin.add_argument("--password", help="omit to be asked for it (recommended)")
    reset = sub.add_parser("reset-data", help="delete ALL data and uploaded files (keeps the schema)")
    reset.add_argument("--yes", action="store_true", help="confirm that ALL data will be deleted")
    reset.add_argument("--keep-admins", action="store_true", help="keep the administrator accounts (and nothing else)")
    sub.add_parser("migrate-check", help="exit 1 unless the database is at the latest migration")
    return parser


def _ask_password() -> str | None:
    first = getpass.getpass("Password for the new administrator: ")
    if first != getpass.getpass("Repeat the password: "):
        print("The passwords do not match.", file=sys.stderr)
        return None
    return first


async def run(args: argparse.Namespace) -> int:
    try:
        if args.command == "create-admin":
            password = args.password if args.password is not None else _ask_password()
            if password is None:
                return 1
            return await create_admin_command(args.email, args.name, password)
        if args.command == "reset-data":
            return await reset_data_command(args.yes, keep_admins=args.keep_admins)
        return await migrate_check_command()
    finally:
        await dispose_engine()


def main(argv: Sequence[str] | None = None) -> int:
    from app.logging_setup import setup_logging

    setup_logging()
    return asyncio.run(run(build_parser().parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
