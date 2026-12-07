"""First administrator (BOOTSTRAP_ADMIN_* and the CLI), the full data wipe, and the removal
of the old demo mode (app.services.bootstrap, app.cli)."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app import cli
from app.config import settings
from app.core.storage import get_storage
from app.services import bootstrap
from tests.conftest import login

STRONG = "Str0ng-Passphrase!"


@pytest.fixture
def bootstrap_env(monkeypatch):
    """Set the three BOOTSTRAP_ADMIN_* settings for one test."""

    def apply(email: str | None, password: str | None, name: str = "Platform Admin") -> None:
        monkeypatch.setattr(settings, "bootstrap_admin_email", email)
        monkeypatch.setattr(settings, "bootstrap_admin_password", password)
        monkeypatch.setattr(settings, "bootstrap_admin_name", name)

    return apply


# ----------------------------------------------------------------------------- start-up bootstrap
async def test_bootstrap_does_nothing_when_not_configured(bootstrap_env, owner_db):
    bootstrap_env(None, None)
    assert await bootstrap.ensure_bootstrap_admin() == "not_configured"
    assert await owner_db.fetchval("SELECT count(*) FROM users") == 0


async def test_bootstrap_creates_the_first_admin_once_and_they_can_sign_in(bootstrap_env, owner_db, client):
    bootstrap_env("Ops.Admin@APU.edu.my", STRONG, name="  Ops   Admin ")
    assert await bootstrap.ensure_bootstrap_admin() == "created"
    row = await owner_db.fetchrow("SELECT * FROM users WHERE role = 'admin'")
    assert row["email"] == "ops.admin@apu.edu.my" and row["full_name"] == "Ops Admin"
    assert row["is_active"] is True and row["email_verified_at"] is not None
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'admin.created'") == 1

    # Every later start finds the account and changes nothing (not even the password).
    before = row["password_hash"]
    bootstrap_env("ops.admin@apu.edu.my", "An0ther-Passphrase!")
    assert await bootstrap.ensure_bootstrap_admin() == "exists"
    assert await owner_db.fetchval("SELECT password_hash FROM users WHERE role = 'admin'") == before
    assert await owner_db.fetchval("SELECT count(*) FROM users") == 1

    await login(client, "ops.admin@apu.edu.my", STRONG)
    me = (await client.get("/api/auth/me")).json()
    assert me["user"]["role"] == "admin" and me["memberships"] == []


async def test_bootstrap_is_safe_when_two_processes_start_together(bootstrap_env, owner_db):
    bootstrap_env("admin@apu.edu.my", STRONG)
    results = await asyncio.gather(bootstrap.ensure_bootstrap_admin(), bootstrap.ensure_bootstrap_admin())
    assert "created" in results
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE role = 'admin'") == 1


@pytest.mark.parametrize(
    ("email", "password", "expected"),
    [
        ("admin@apu.edu.my", "short", "weak_password"),  # the normal password rules apply
        ("admin@apu.edu.my", None, "error"),  # only one of the two settings
        (None, STRONG, "error"),
    ],
)
async def test_bootstrap_refuses_bad_settings_without_crashing(bootstrap_env, owner_db, email, password, expected):
    bootstrap_env(email, password)
    assert await bootstrap.ensure_bootstrap_admin() == expected
    assert await owner_db.fetchval("SELECT count(*) FROM users") == 0


async def test_bootstrap_never_promotes_an_existing_account(bootstrap_env, factory, owner_db):
    lecturer = await factory.user("lecturer", email="someone@apu.edu.my")
    bootstrap_env("someone@apu.edu.my", STRONG)
    assert await bootstrap.ensure_bootstrap_admin() == "error"
    assert await owner_db.fetchval("SELECT role FROM users WHERE id = $1", lecturer["id"]) == "lecturer"


# ----------------------------------------------------------------------------- CLI
async def test_cli_create_admin_checks_the_password_and_is_idempotent(factory, owner_db, capsys):
    assert await cli.create_admin_command("ops@apu.edu.my", "Ops Admin", "short") == 1  # weak password refused
    assert await cli.create_admin_command("ops@apu.edu.my", "   ", STRONG) == 2  # a name is required
    assert await cli.create_admin_command("ops@apu.edu.my", "Ops Admin", STRONG) == 0
    assert "Created administrator" in capsys.readouterr().out
    assert await cli.create_admin_command("ops@apu.edu.my", "Ops Admin", STRONG) == 0  # idempotent
    assert "Already exists" in capsys.readouterr().out
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE email = 'ops@apu.edu.my' AND role = 'admin'") == 1

    student = await factory.user("student")
    assert await cli.create_admin_command(student["email"], "X", STRONG) == 1  # never promoted
    assert await owner_db.fetchval("SELECT role FROM users WHERE id = $1", student["id"]) == "student"


async def test_cli_migrate_check_and_reset_data_confirmation(capsys):
    assert await cli.migrate_check_command() == 0
    assert "up to date" in capsys.readouterr().out
    assert await cli.reset_data_command(confirmed=False) == 2  # --yes is required to wipe everything
    assert cli.build_parser().parse_args(["reset-data", "--yes"]).yes is True
    with pytest.raises(SystemExit):  # the old demo commands are gone
        cli.build_parser().parse_args(["seed"])


async def test_reset_data_wipes_rows_and_files_then_recreates_the_bootstrap_admin(
    bootstrap_env, factory, owner_db, capsys
):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"])
    key = f"briefs/{campaign}/{uuid.uuid4().hex}.md"
    await get_storage().put(key, b"# Brief", "text/markdown")
    await owner_db.execute(
        """INSERT INTO briefs (campaign_id, owner_lecturer_id, version_no, is_current, source_text, status, storage_key)
           VALUES ($1, $2, 1, true, 'Brief', 'ready', $3)""",
        campaign, lecturer["id"], key,
    )
    assert await get_storage().exists(key)

    bootstrap_env("admin@apu.edu.my", STRONG)
    assert await cli.reset_data_command(confirmed=True) == 0
    out = capsys.readouterr().out
    assert "All data was deleted" in out and "created again" in out
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns") == 0
    assert not await get_storage().exists(key)  # uploaded files go with their rows
    users = await owner_db.fetch("SELECT email, role FROM users")
    assert [(u["email"], u["role"]) for u in users] == [("admin@apu.edu.my", "admin")]


async def test_reset_data_can_keep_the_administrators(factory, owner_db, capsys):
    admin = await factory.user("admin")
    lecturer = await factory.user("lecturer")
    await factory.campaign(lecturer["id"], status="open")
    await factory.user("student")
    assert await cli.reset_data_command(confirmed=True, keep_admins=True) == 0
    assert "except the administrator accounts" in capsys.readouterr().out
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns") == 0
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log") == 0
    users = await owner_db.fetch("SELECT id, role FROM users")
    assert [(u["id"], u["role"]) for u in users] == [(admin["id"], "admin")]
    assert cli.build_parser().parse_args(["reset-data", "--yes", "--keep-admins"]).keep_admins is True


# ----------------------------------------------------------------------------- demo mode is gone
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/demo/accounts"),
        ("POST", "/api/demo/login"),
        ("POST", "/api/demo/switch"),
        ("POST", "/api/demo/reset"),
        ("GET", "/api/demo/tour"),
    ],
)
async def test_demo_routes_no_longer_exist(client, method, path):
    response = await client.request(method, path, json={"demo_key": "admin"} if method == "POST" else None)
    assert response.status_code == 404


async def test_openapi_has_no_demo_fields(client):
    spec = (await client.get("/api/openapi.json")).json()
    assert not any(path.startswith("/api/demo") for path in spec["paths"])
    text = str(spec["components"]["schemas"])
    for word in ("demo_mode", "demo_key", "impersonat", "is_demo_account", "switched_account"):
        assert word not in text
