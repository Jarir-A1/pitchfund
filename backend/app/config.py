"""Application settings, read from environment variables (and an optional .env file).

Every value has a safe local-development default, so `uv run uvicorn app.main:app` works
on a fresh checkout. Production deployments override them through the host's
environment-variable settings. See .env.example for a commented list.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _split_csv(value: object) -> object:
    """Allow list settings to be written as `a,b,c` in an environment variable."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            import json

            return json.loads(stripped)
        return [item.strip() for item in stripped.split(",") if item.strip()]
    return value


# The test suite sets PITCHFUND_IGNORE_ENV_FILE=1 so a developer's own .env (API keys, other
# secrets, local URLs) can never change what the tests see.
_ENV_FILES = None if os.environ.get("PITCHFUND_IGNORE_ENV_FILE") == "1" else (BACKEND_DIR / ".env", ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ------------------------------------------------------------------ general
    app_name: str = "PitchFund"
    environment: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"
    log_json: bool = False
    # Public URL of the web app. Used to build links inside emails (invites, resets).
    public_base_url: str = "http://localhost:3000"
    # Browser origins allowed to call the API directly (the web app proxy is same-origin).
    allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])
    # Secret used as a pepper when hashing session / email tokens. MUST be changed in production.
    secret_key: str = "dev-only-change-me-0f6c3e9a1b7d4c2e8a5f"

    # ----------------------------------------------------------------- database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5433/pitchfund"
    # Non-owner role every request switches to (SET LOCAL ROLE) so row-level security applies.
    db_app_role: str = "pitchfund_app"
    db_pool_size: int = 10
    db_max_overflow: int = 10
    # Set to 0 when connecting through a transaction-mode pooler (PgBouncer / Supavisor).
    db_statement_cache_size: int = 100

    # ------------------------------------------------------------- auth / cookies
    session_cookie_name: str = "pf_session"
    cookie_secure: bool = False  # True in production (HTTPS)
    session_hours: int = 12
    remember_me_days: int = 14
    invite_valid_days: int = 7
    reset_valid_hours: int = 2
    login_rate_limit_per_minute: int = 8

    # Student accounts must use one of these email domains (FR5: verified university email).
    student_email_domains: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["mail.apu.edu.my"])

    # ------------------------------------------------------- first administrator
    # FR1: no API route can create an administrator. On start-up, if both values are set and
    # that account does not exist yet, it is created (app/services/bootstrap.py). An existing
    # account is never changed, so remove the password from the server settings after the
    # first start. Alternative: python -m app.cli create-admin --email ... --name ...
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None
    bootstrap_admin_name: str = "PitchFund Administrator"

    # ---------------------------------------------------------------- storage
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_dir: str = str(BACKEND_DIR / "data" / "uploads")
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    max_upload_mb_proposal: int = 10
    max_upload_mb_slides: int = 25
    max_upload_mb_document: int = 10

    # ------------------------------------------------------------------ email
    email_backend: Literal["console", "smtp", "resend"] = "console"
    email_from: str = "PitchFund <no-reply@pitchfund.local>"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = True
    resend_api_key: str | None = None

    # ------------------------------------------------------------------- AI
    # auto: per role, the first provider whose key is set (Coach: OpenAI -> Gemini -> offline,
    #       Judge: Anthropic -> Groq -> offline).
    # paid: Coach = OpenAI gpt-6-luna, Judge = Claude Haiku 5.5
    # free: Coach = Gemini 3.8 Flash (free tier), Judge = gpt-oss-120b on Groq (free tier)
    # offline: deterministic built-in Coach and Judge, no API key needed
    # custom: use the AI_COACH_* / AI_JUDGE_* values below exactly
    ai_preset: Literal["auto", "paid", "free", "offline", "custom"] = "auto"
    ai_coach_provider: str | None = None
    ai_coach_model: str | None = None
    ai_coach_fallback_model: str | None = None
    ai_coach_effort: str | None = None
    ai_judge_provider: str | None = None
    ai_judge_model: str | None = None
    ai_judge_fallback_model: str | None = None
    ai_judge_effort: str | None = None
    ai_judge_concurrency: int | None = None
    # NFR3 requires different model families for the Coach and the Judge.
    ai_allow_same_family: bool = False
    ai_request_timeout_s: float = 90.0

    openai_api_key: str | None = None
    openai_base_url: str | None = None
    anthropic_api_key: str | None = None
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # -------------------------------------------------------------- retrieval
    # Local sentence-transformer embeddings via ONNX (IR 2.4.6). Student text never leaves
    # the server for indexing. Changing the dimension requires a fresh migration.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_cache_dir: str = str(BACKEND_DIR / "data" / "models")
    # Type-aware chunking (IR 3.7.2). Window values chosen with the retrieval benchmark
    # (app/evaluation/retrieval_benchmark.py; saved results in app/evaluation/results/).
    proposal_chunk_tokens: int = 350
    proposal_chunk_overlap: int = 60
    brief_overlap_tokens: int = 40
    retrieval_mode: Literal["hybrid", "vector", "lexical"] = "hybrid"
    retrieval_top_k: int = 4
    rrf_k: int = 60

    # ------------------------------------------------------------------ judge
    judge_max_attempts: int = 3
    judge_min_proposal_quote_words: int = 6
    judge_min_rubric_quote_words: int = 4
    judge_max_quote_chars: int = 900

    # ------------------------------------------------------------------ worker
    run_worker_in_process: bool = True
    worker_poll_interval_s: float = 1.0
    worker_stale_lock_minutes: int = 15

    @field_validator("allowed_origins", "student_email_domains", mode="before")
    @classmethod
    def _csv_lists(cls, value: object) -> object:
        return _split_csv(value)

    @field_validator(
        "bootstrap_admin_email", "bootstrap_admin_password",
        "s3_endpoint_url", "s3_bucket", "s3_region", "s3_access_key_id", "s3_secret_access_key",
        "smtp_host", "smtp_username", "smtp_password", "resend_api_key",
        "ai_coach_provider", "ai_coach_model", "ai_coach_fallback_model", "ai_coach_effort",
        "ai_judge_provider", "ai_judge_model", "ai_judge_fallback_model", "ai_judge_effort", "ai_judge_concurrency",
        "openai_api_key", "openai_base_url", "anthropic_api_key", "gemini_api_key", "groq_api_key",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """`KEY=` (an empty line in .env or a blank box in a hosting dashboard) means "not set",
        not "set to an empty string" - e.g. an empty S3_ENDPOINT_URL must fall back to AWS S3."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalise_database_url(cls, value: object) -> object:
        """Accept the connection string exactly as Neon/Supabase/Render show it.

        postgres:// or postgresql://  -> postgresql+asyncpg://
        ?sslmode=require              -> ?ssl=require   (asyncpg's name for it)
        channel_binding=...           -> removed (asyncpg negotiates it itself)
        """
        if not isinstance(value, str):
            return value
        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

        url = value.strip()
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+asyncpg://" + url[len(prefix):]
        parts = urlsplit(url)
        query = []
        for key, val in parse_qsl(parts.query, keep_blank_values=True):
            if key == "channel_binding":
                continue
            if key == "sslmode":
                key = "ssl"
            query.append((key, val))
        return urlunsplit(parts._replace(query=urlencode(query)))

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def sync_database_url(self) -> str:
        """URL used by Alembic (still asyncpg; Alembic runs it through an async engine)."""
        return self.database_url


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
