"""ORM models for the whole platform.

The sixteen tables from the Investigation Report (Section 3.6.2, Figure 52) are marked
[IR]. The remaining tables are infrastructure that a working system needs (sessions,
email tokens, the job queue) or that implement a requirement whose storage the ER
diagram did not draw (score overrides FR30, the agreement study, the fairness audit
NFR6, length-bias probe variants, data-notice acknowledgements FR33).

Integrity rules that must hold even if application code is wrong live in the database
itself (see migrations/versions/0001_initial.py):
  * row-level security on every tenant table (NFR1)
  * append-only triggers on ledger_entries, judge_scores, score_overrides, audit_log
  * the ledger validation trigger (balance >= 0, per-team cap, no self-investment) (NFR2)
  * the evidence gate trigger on judge_scores (quotes must equal the stored source text) (FR24)
  * awards: published_at requires confirmed_by (FR29)
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.config import settings
from app.db.base import Base, created_at_col, enum_check, owner_fk, updated_at_col, uuid_pk
from app.db.enums import (
    BackerVisibility,
    CampaignStatus,
    CitationVerdict,
    CoachMode,
    CoachStatus,
    EmailKind,
    EmailStatus,
    EntryType,
    FundingVisibility,
    HintStatus,
    JobStatus,
    LanguageBackground,
    OverrideReason,
    ParseMethod,
    ProbeVariantKind,
    ProcessingStatus,
    Residency,
    Role,
    RubricStatus,
    RunPurpose,
    RunStatus,
    ScoreStatus,
    ScoringMode,
    Severity,
    SourceType,
    TeamRole,
    TokenPurpose,
    WalletKind,
)

# =============================================================================
# Users and authentication
# =============================================================================


class User(Base):
    """[IR] users. Platform-level (not tenant-scoped): one person can take part in
    campaigns owned by different lecturers."""

    __tablename__ = "users"
    __table_args__ = (
        enum_check("role", Role),
        sa.CheckConstraint(
            "investor_type IS NULL OR investor_type IN ('alumni','industry','academic','other')",
            name="investor_type_valid",
        ),
        sa.Index("uq_users_email_lower", sa.text("lower(email)"), unique=True),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(sa.String(320), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(sa.Text)  # NULL until an invite is accepted
    full_name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    role: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())
    email_verified_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    investor_type: Mapped[str | None] = mapped_column(sa.String(16))
    organisation: Mapped[str | None] = mapped_column(sa.String(200))
    department: Mapped[str | None] = mapped_column(sa.String(200))
    last_login_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    deactivated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class AuthSession(Base):
    """Server-side login session. The browser only holds a random token in an
    httpOnly cookie; we store its HMAC so a database leak does not leak sessions."""

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(sa.String(128), nullable=False, unique=True)
    created_at: Mapped[datetime] = created_at_col()
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(sa.String(64))
    user_agent: Mapped[str | None] = mapped_column(sa.String(400))


class EmailToken(Base):
    """One-time tokens for invitations, email verification and password resets."""

    __tablename__ = "email_tokens"
    __table_args__ = (enum_check("purpose", TokenPurpose),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    token_hash: Mapped[str] = mapped_column(sa.String(128), nullable=False, unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at_col()


class UserDemographics(Base):
    """Optional, self-declared, consented attributes used ONLY in aggregate for the
    fairness audit (NFR6). Lecturers never read individual rows: the database exposes
    them only through a k-anonymous aggregate function."""

    __tablename__ = "user_demographics"
    __table_args__ = (
        enum_check("language_background", LanguageBackground),
        enum_check("residency", Residency),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    language_background: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    residency: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    consented_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_col()


# =============================================================================
# Campaigns, rubrics and briefs
# =============================================================================


class Campaign(Base):
    """[IR] campaigns. The tenant root: owner_lecturer_id decides who may see the cohort."""

    __tablename__ = "campaigns"
    __table_args__ = (
        enum_check("status", CampaignStatus),
        enum_check("scoring_mode", ScoringMode),
        enum_check("funding_visibility", FundingVisibility),
        enum_check("backer_visibility", BackerVisibility),
        sa.CheckConstraint("rubric_weight >= 0 AND rubric_weight <= 1", name="rubric_weight_range"),
        sa.CheckConstraint("funding_weight >= 0 AND funding_weight <= 1", name="funding_weight_range"),
        sa.CheckConstraint("abs((rubric_weight + funding_weight) - 1) < 0.0001", name="weights_sum_to_one"),
        sa.CheckConstraint("investment_cap > 0", name="investment_cap_positive"),
        sa.CheckConstraint("student_opening_balance >= 0", name="student_balance_nonneg"),
        sa.CheckConstraint("investor_opening_balance >= 0", name="investor_balance_nonneg"),
        sa.CheckConstraint("min_distinct_allocations >= 0", name="min_allocations_nonneg"),
        sa.CheckConstraint("coach_hourly_limit > 0", name="coach_limit_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    title: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    module_code: Mapped[str | None] = mapped_column(sa.String(40))
    description: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default=CampaignStatus.DRAFT.value)
    opens_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    closes_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    # Funding rules (FR3, FR13-FR15)
    student_opening_balance: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="1000")
    investor_opening_balance: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="2000")
    investment_cap: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="500")
    min_distinct_allocations: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="3")
    exclude_incomplete_wallets: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())

    # Scoring (FR25, FR26). Default 0.90 / 0.10 after the survey (IR 3.7.5).
    scoring_mode: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default=ScoringMode.GRADED.value)
    rubric_weight: Mapped[Decimal] = mapped_column(sa.Numeric(4, 3), nullable=False, server_default="0.900")
    funding_weight: Mapped[Decimal] = mapped_column(sa.Numeric(4, 3), nullable=False, server_default="0.100")

    # Visibility and privacy (FR17-FR21)
    funding_visibility: Mapped[str] = mapped_column(sa.String(24), nullable=False, server_default=FundingVisibility.LIVE.value)
    funding_threshold: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="10")
    backer_visibility: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, server_default=BackerVisibility.LECTURER_ONLY.value
    )
    anonymised_display: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    external_investors_enabled: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    show_ranking_to_participants: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())

    # Coach (FR12)
    coach_hourly_limit: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="10")

    # Data handling (FR33, NFR11)
    data_notice: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    retention_days: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="365")
    settings_version: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="1")

    # The campaign this one was copied from. A plain id, not a foreign key: deleting the source
    # must neither touch nor be blocked by its copies (migration 0006).
    cloned_from_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
    opened_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    funding_started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    locked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    review_started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class Rubric(Base):
    """[IR] rubrics. Versioned upload of the marking rubric.

    source_text    = normalised text extracted from the uploaded file
    canonical_text = text rebuilt from the lecturer-confirmed criteria; every rubric
                     quotation the Judge makes is verified against THIS text.
    """

    __tablename__ = "rubrics"
    __table_args__ = (
        enum_check("status", RubricStatus),
        enum_check("parse_method", ParseMethod),
        sa.UniqueConstraint("campaign_id", "version_no"),
        sa.Index("uq_rubrics_current", "campaign_id", unique=True, postgresql_where=sa.text("is_current")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    version_no: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())
    source_filename: Mapped[str | None] = mapped_column(sa.String(300))
    storage_key: Mapped[str | None] = mapped_column(sa.String(500))
    mime_type: Mapped[str | None] = mapped_column(sa.String(120))
    source_text: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    canonical_text: Mapped[str | None] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default=RubricStatus.PARSED.value)
    parse_method: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default=ParseMethod.HEURISTIC.value)
    quality_report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = created_at_col()
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    criteria: Mapped[list[RubricCriterion]] = relationship(
        back_populates="rubric", order_by="RubricCriterion.position", cascade="all, delete-orphan"
    )


class RubricCriterion(Base):
    """[IR] rubric_criteria. One addressable criterion (FR4).

    char_start/char_end locate the DESCRIPTOR inside rubrics.canonical_text. A rubric
    quotation is only valid if it lies inside the span of the criterion being scored.
    """

    __tablename__ = "rubric_criteria"
    __table_args__ = (
        sa.UniqueConstraint("rubric_id", "code"),
        sa.CheckConstraint("max_score > 0", name="max_score_positive"),
        sa.CheckConstraint("weight >= 0", name="weight_nonneg"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    rubric_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("rubrics.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    code: Mapped[str] = mapped_column(sa.String(12), nullable=False)
    title: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    descriptor_text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    char_start: Mapped[int | None] = mapped_column(sa.Integer)
    char_end: Mapped[int | None] = mapped_column(sa.Integer)
    max_score: Mapped[Decimal] = mapped_column(sa.Numeric(6, 2), nullable=False)
    weight: Mapped[Decimal] = mapped_column(sa.Numeric(6, 4), nullable=False)
    position: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    # Parsed level bands, e.g. [{"label": "Excellent", "min": 21, "max": 25, "text": "..."}]
    levels: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))

    rubric: Mapped[Rubric] = relationship(back_populates="criteria")


class Brief(Base):
    """Assignment brief (versioned). Retrieved by the Coach only (IR Table 16)."""

    __tablename__ = "briefs"
    __table_args__ = (
        sa.UniqueConstraint("campaign_id", "version_no"),
        sa.Index("uq_briefs_current", "campaign_id", unique=True, postgresql_where=sa.text("is_current")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    version_no: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())
    source_filename: Mapped[str | None] = mapped_column(sa.String(300))
    storage_key: Mapped[str | None] = mapped_column(sa.String(500))
    mime_type: Mapped[str | None] = mapped_column(sa.String(120))
    source_text: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default=ProcessingStatus.READY.value)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = created_at_col()


class NoticeAcknowledgement(Base):
    """A participant acknowledged the campaign's data-handling notice (FR33)."""

    __tablename__ = "notice_acknowledgements"
    __table_args__ = (sa.UniqueConstraint("campaign_id", "user_id", "settings_version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    settings_version: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    acknowledged_at: Mapped[datetime] = created_at_col()


# =============================================================================
# Teams and submissions
# =============================================================================


class Team(Base):
    """[IR] teams."""

    __tablename__ = "teams"
    __table_args__ = (
        sa.UniqueConstraint("campaign_id", "code"),
        sa.Index(
            "uq_teams_campaign_name_active",
            "campaign_id",
            sa.text("lower(name)"),
            unique=True,
            postgresql_where=sa.text("removed_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    code: Mapped[str] = mapped_column(sa.String(12), nullable=False)  # "T04" - used in anonymised display (FR19)
    join_code: Mapped[str] = mapped_column(sa.String(16), nullable=False, unique=True)
    idea: Mapped[str] = mapped_column(sa.String(160), nullable=False, server_default="")
    summary: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")  # one-screen card (FR16)
    highlights: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    color_index: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    low_visibility: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())  # FR20
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
    removed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    members: Mapped[list[TeamMember]] = relationship(back_populates="team")


class TeamMember(Base):
    """[IR] team_members. A student belongs to at most one team per campaign (FR5)."""

    __tablename__ = "team_members"
    __table_args__ = (
        enum_check("role_in_team", TeamRole),
        sa.Index(
            "uq_team_members_campaign_user_active",
            "campaign_id",
            "user_id",
            unique=True,
            postgresql_where=sa.text("removed_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    role_in_team: Mapped[str] = mapped_column(sa.String(12), nullable=False, server_default=TeamRole.MEMBER.value)
    joined_at: Mapped[datetime] = created_at_col()
    removed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    team: Mapped[Team] = relationship(back_populates="members")
    # team_members has two FKs to users (user_id, owner_lecturer_id): name the one we follow.
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class Submission(Base):
    """[IR] submissions. Every upload creates a new version; exactly one is current (FR7, FR8).

    proposal_text is the normalised AND sanitised text (NFR7). Character offsets in
    document_chunks and judge_scores refer to this exact string.
    """

    __tablename__ = "submissions"
    __table_args__ = (
        enum_check("proposal_status", ProcessingStatus),
        sa.UniqueConstraint("team_id", "version_no"),
        sa.Index("uq_submissions_current", "team_id", unique=True, postgresql_where=sa.text("is_current")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    version_no: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())

    proposal_filename: Mapped[str | None] = mapped_column(sa.String(300))
    proposal_storage_key: Mapped[str | None] = mapped_column(sa.String(500))
    proposal_mime: Mapped[str | None] = mapped_column(sa.String(120))
    proposal_size: Mapped[int | None] = mapped_column(sa.Integer)
    proposal_sha256: Mapped[str | None] = mapped_column(sa.String(64))
    proposal_text: Mapped[str | None] = mapped_column(sa.Text)
    proposal_word_count: Mapped[int | None] = mapped_column(sa.Integer)
    proposal_status: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default=ProcessingStatus.NONE.value)
    proposal_error: Mapped[str | None] = mapped_column(sa.Text)
    # {hidden_text_removed: int, hidden_samples: [...], injection_spans: [...], flags: [...]}
    sanitisation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))

    slides_filename: Mapped[str | None] = mapped_column(sa.String(300))
    slides_storage_key: Mapped[str | None] = mapped_column(sa.String(500))
    slides_mime: Mapped[str | None] = mapped_column(sa.String(120))
    slides_size: Mapped[int | None] = mapped_column(sa.Integer)

    video_url: Mapped[str | None] = mapped_column(sa.String(500))
    change_summary: Mapped[str] = mapped_column(sa.String(200), nullable=False, server_default="")
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    submitted_at: Mapped[datetime] = created_at_col()


class DocumentChunk(Base):
    """[IR] document_chunks. The shared retrieval corpus (rubric, brief, proposal).

    Invariant: content_text == <source text>[char_start:char_end].
    """

    __tablename__ = "document_chunks"
    __table_args__ = (
        enum_check("source_type", SourceType),
        sa.Index("ix_document_chunks_source", "source_type", "source_id"),
        sa.Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        sa.Index("ix_document_chunks_tsv", "tsv", postgresql_using="gin"),
        sa.CheckConstraint("char_end > char_start", name="span_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    source_type: Mapped[str] = mapped_column(sa.String(12), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, nullable=False)
    criterion_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("rubric_criteria.id", ondelete="CASCADE"))
    chunk_index: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(sa.String(300))
    content_text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    char_start: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(settings.embedding_dim))
    embedding_model: Mapped[str | None] = mapped_column(sa.String(120))
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR, sa.Computed("to_tsvector('english'::regconfig, content_text)", persisted=True)
    )
    created_at: Mapped[datetime] = created_at_col()


class ProbeVariant(Base):
    """Padded / trimmed copies of a proposal used by the length-bias probe (IR 3.8).
    Kept apart from real submissions so a team's version history stays truthful."""

    __tablename__ = "probe_variants"
    __table_args__ = (enum_check("kind", ProbeVariantKind),)

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    base_submission_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("submissions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(sa.String(12), nullable=False)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    word_count: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    created_at: Mapped[datetime] = created_at_col()


# =============================================================================
# Virtual dollar ledger (IR 3.6.3)
# =============================================================================


class Wallet(Base):
    """[IR] wallets. One per participant per campaign (FR13). The balance is DERIVED from
    the ledger (opening_balance - INVEST + REVERSAL); it is never stored."""

    __tablename__ = "wallets"
    __table_args__ = (
        enum_check("kind", WalletKind),
        sa.UniqueConstraint("campaign_id", "user_id"),
        sa.CheckConstraint("opening_balance >= 0", name="opening_nonneg"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    kind: Mapped[str] = mapped_column(sa.String(12), nullable=False)
    opening_balance: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    # Incremented by the ledger trigger on every entry. Not a balance: it makes two
    # concurrent writers on one wallet conflict even under REPEATABLE READ.
    ledger_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))  # investor removed
    created_at: Mapped[datetime] = created_at_col()


class LedgerEntry(Base):
    """[IR] ledger_entries. APPEND-ONLY. A withdrawal is a REVERSAL row pointing at the
    original INVEST row; nothing is ever updated or deleted (enforced by trigger)."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        enum_check("entry_type", EntryType),
        sa.CheckConstraint("amount > 0", name="amount_positive"),
        sa.CheckConstraint(
            "(entry_type = 'INVEST' AND reversal_of IS NULL) OR (entry_type = 'REVERSAL' AND reversal_of IS NOT NULL)",
            name="reversal_shape",
        ),
        sa.Index("ix_ledger_wallet_team", "wallet_id", "team_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    wallet_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("wallets.id"), nullable=False, index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id"), nullable=False, index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id"), nullable=False, index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    amount: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    entry_type: Mapped[str] = mapped_column(sa.String(10), nullable=False)
    reversal_of: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("ledger_entries.id"), unique=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(sa.String(200))
    created_at: Mapped[datetime] = created_at_col()


# =============================================================================
# Pitch Coach (IR 3.7.3)
# =============================================================================


class CoachSession(Base):
    """[IR] coach_sessions. One coaching request. Never read by the Judge (NFR3)."""

    __tablename__ = "coach_sessions"
    __table_args__ = (enum_check("mode", CoachMode), enum_check("status", CoachStatus))

    id: Mapped[uuid.UUID] = uuid_pk()
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    submission_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("submissions.id"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    mode: Mapped[str] = mapped_column(sa.String(10), nullable=False)
    question: Mapped[str | None] = mapped_column(sa.Text)
    input_sha256: Mapped[str | None] = mapped_column(sa.String(64))
    status: Mapped[str] = mapped_column(sa.String(12), nullable=False)
    refusal_category: Mapped[str | None] = mapped_column(sa.String(40))
    refusal_message: Mapped[str | None] = mapped_column(sa.Text)
    answer: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # ask mode: explanation + quotes
    model_provider: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    model_name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    prompt_version: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(sa.Integer)
    input_tokens: Mapped[int | None] = mapped_column(sa.Integer)
    output_tokens: Mapped[int | None] = mapped_column(sa.Integer)
    items_generated: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    items_filtered: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(sa.Text)
    # Migration 0005 (the Coach runs as a background job): a pasted draft waits here for the
    # worker and is cleared as soon as the request finishes; never copied into jobs.payload.
    pending_input: Mapped[str | None] = mapped_column(sa.Text)
    neutralised_passages: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_col()

    hints: Mapped[list[CoachHint]] = relationship(back_populates="session", order_by="CoachHint.position")


class CoachHint(Base):
    """[IR] coach_hints. A single gap flag. `filtered` hints were blocked by the output
    filter and are kept (not shown) so guardrail behaviour can be audited."""

    __tablename__ = "coach_hints"
    __table_args__ = (enum_check("status", HintStatus), enum_check("severity", Severity))

    id: Mapped[uuid.UUID] = uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("coach_sessions.id", ondelete="CASCADE"), index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    criterion_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("rubric_criteria.id"))
    rubric_chunk_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("document_chunks.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    severity: Mapped[str] = mapped_column(sa.String(8), nullable=False)
    rubric_quote: Mapped[str] = mapped_column(sa.Text, nullable=False)
    observation: Mapped[str] = mapped_column(sa.Text, nullable=False)  # ER: hint_text
    question: Mapped[str | None] = mapped_column(sa.Text)
    draft_quote: Mapped[str | None] = mapped_column(sa.Text)
    filtered: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    filter_reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    position: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_col()

    session: Mapped[CoachSession] = relationship(back_populates="hints")


# =============================================================================
# AI Judge (IR 3.7.4)
# =============================================================================


class JudgeRun(Base):
    """[IR] judge_runs. Records everything needed to reproduce a result (NFR13)."""

    __tablename__ = "judge_runs"
    __table_args__ = (enum_check("purpose", RunPurpose), enum_check("status", RunStatus))

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    purpose: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default=RunPurpose.OFFICIAL.value)
    study_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)  # groups runs of one evaluation study
    condition_label: Mapped[str | None] = mapped_column(sa.String(60))
    run_index: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="1")
    status: Mapped[str] = mapped_column(sa.String(20), nullable=False, server_default=RunStatus.QUEUED.value)
    provider: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    model_name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    model_family: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    prompt_version: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    temperature: Mapped[Decimal | None] = mapped_column(sa.Numeric(3, 2))  # requested
    temperature_applied: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    effort: Mapped[str | None] = mapped_column(sa.String(16))
    embedding_model: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    retrieval_params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    random_seed: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    submission_order: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    total_tasks: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    completed_tasks: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    verified_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    escalated_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    first_attempt_pass: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    total_attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    input_tokens: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    is_stale: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    status_message: Mapped[str | None] = mapped_column(sa.Text)
    error: Mapped[str | None] = mapped_column(sa.Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at_col()
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class JudgeScore(Base):
    """[IR] judge_scores. APPEND-ONLY. A `verified` row is only accepted by the database if
    both quotations equal the stored source text at the stored offsets (FR23, FR24)."""

    __tablename__ = "judge_scores"
    __table_args__ = (
        enum_check("status", ScoreStatus),
        # One score per (run, submission, criterion, probe variant). COALESCE makes the
        # NULL probe variant (a normal scoring task) participate in uniqueness.
        sa.Index(
            "uq_judge_scores_task",
            "run_id",
            "submission_id",
            "criterion_id",
            sa.text("coalesce(probe_variant_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            unique=True,
        ),
        sa.CheckConstraint(
            "status <> 'verified' OR (score IS NOT NULL AND rubric_quote IS NOT NULL AND proposal_quote IS NOT NULL "
            "AND char_start IS NOT NULL AND char_end IS NOT NULL AND rubric_char_start IS NOT NULL "
            "AND rubric_char_end IS NOT NULL)",
            name="verified_has_evidence",
        ),
        sa.CheckConstraint("status <> 'escalated' OR score IS NULL", name="escalated_has_no_score"),
        sa.CheckConstraint("score IS NULL OR (score >= 0 AND score <= max_score)", name="score_in_range"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("judge_runs.id", ondelete="CASCADE"), index=True)
    submission_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("submissions.id"), index=True)
    probe_variant_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("probe_variants.id"))
    criterion_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("rubric_criteria.id"), index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    status: Mapped[str] = mapped_column(sa.String(12), nullable=False)
    score: Mapped[Decimal | None] = mapped_column(sa.Numeric(6, 2))
    max_score: Mapped[Decimal] = mapped_column(sa.Numeric(6, 2), nullable=False)
    rubric_quote: Mapped[str | None] = mapped_column(sa.Text)
    rubric_char_start: Mapped[int | None] = mapped_column(sa.Integer)
    rubric_char_end: Mapped[int | None] = mapped_column(sa.Integer)
    proposal_quote: Mapped[str | None] = mapped_column(sa.Text)
    char_start: Mapped[int | None] = mapped_column(sa.Integer)  # offsets into the proposal text
    char_end: Mapped[int | None] = mapped_column(sa.Integer)
    quote_verified: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="1")
    failure_log: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    flags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    retrieved_chunk_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    position_in_batch: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    criterion_position: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(sa.Integer)
    input_tokens: Mapped[int | None] = mapped_column(sa.Integer)
    output_tokens: Mapped[int | None] = mapped_column(sa.Integer)
    raw_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at_col()


class ScoreOverride(Base):
    """A lecturer's override of one criterion score, with a reason (FR30). APPEND-ONLY:
    the newest row for a score is the effective one; earlier rows remain as history."""

    __tablename__ = "score_overrides"
    __table_args__ = (enum_check("reason_category", OverrideReason),)

    id: Mapped[uuid.UUID] = uuid_pk()
    score_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("judge_scores.id"), index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("judge_runs.id", ondelete="CASCADE"), index=True)
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    previous_score: Mapped[Decimal | None] = mapped_column(sa.Numeric(6, 2))
    new_score: Mapped[Decimal] = mapped_column(sa.Numeric(6, 2), nullable=False)
    reason_category: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    reason_text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = created_at_col()


class Award(Base):
    """[IR] awards. A row with confirmed_by IS NULL is a PROPOSAL. The database refuses
    to mark a row published unless a human confirmed it (FR29)."""

    __tablename__ = "awards"
    __table_args__ = (
        enum_check("scoring_mode", ScoringMode),
        sa.CheckConstraint(
            "ai_proposed_award IS NULL OR ai_proposed_award IN ('1st','2nd','3rd','funding_prize')",
            name="ai_award_valid",
        ),
        sa.CheckConstraint(
            "final_award IS NULL OR final_award IN ('1st','2nd','3rd','funding_prize')", name="final_award_valid"
        ),
        sa.CheckConstraint("published_at IS NULL OR confirmed_by IS NOT NULL", name="published_requires_confirmation"),
        sa.Index("ix_awards_campaign_current", "campaign_id", postgresql_where=sa.text("superseded_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    team_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("teams.id"), index=True)
    judge_run_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("judge_runs.id"))
    scoring_mode: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    rubric_score: Mapped[Decimal | None] = mapped_column(sa.Numeric(6, 2))  # 0-100, weighted criteria
    funding_total: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    r_norm: Mapped[Decimal | None] = mapped_column(sa.Numeric(6, 4))
    f_norm: Mapped[Decimal | None] = mapped_column(sa.Numeric(6, 4))
    composite_score: Mapped[Decimal | None] = mapped_column(sa.Numeric(6, 4))
    ai_proposed_rank: Mapped[int | None] = mapped_column(sa.Integer)
    ai_proposed_award: Mapped[str | None] = mapped_column(sa.String(16))
    funding_prize_rank: Mapped[int | None] = mapped_column(sa.Integer)
    final_rank: Mapped[int | None] = mapped_column(sa.Integer)
    final_award: Mapped[str | None] = mapped_column(sa.String(16))
    is_complete: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    adjustment_note: Mapped[str | None] = mapped_column(sa.Text)
    published_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


# =============================================================================
# Evaluation studies (IR 3.8)
# =============================================================================


class LecturerMark(Base):
    """Blind lecturer marks for the agreement study (weighted kappa, ICC, Spearman)."""

    __tablename__ = "lecturer_marks"
    __table_args__ = (sa.UniqueConstraint("submission_id", "criterion_id", "marked_by"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    submission_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("submissions.id"), index=True)
    criterion_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("rubric_criteria.id"))
    score: Mapped[Decimal] = mapped_column(sa.Numeric(6, 2), nullable=False)
    note: Mapped[str | None] = mapped_column(sa.Text)
    marked_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class CitationAudit(Base):
    """Manual audit verdict on one verified citation (IR 3.8 citation accuracy study)."""

    __tablename__ = "citation_audits"
    __table_args__ = (enum_check("verdict", CitationVerdict), sa.UniqueConstraint("score_id", "auditor_id"))

    id: Mapped[uuid.UUID] = uuid_pk()
    score_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("judge_scores.id"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    owner_lecturer_id: Mapped[uuid.UUID] = owner_fk()
    auditor_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"), nullable=False)
    verdict: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = created_at_col()


# =============================================================================
# Infrastructure
# =============================================================================


class Job(Base):
    """Durable background job queue (Postgres, SELECT ... FOR UPDATE SKIP LOCKED).
    Not tenant-scoped: rows hold only identifiers and progress, never content."""

    __tablename__ = "jobs"
    __table_args__ = (
        enum_check("status", JobStatus),
        sa.Index("ix_jobs_pick", "status", "run_after"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, index=True)
    owner_lecturer_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(sa.String(12), nullable=False, server_default=JobStatus.QUEUED.value)
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="200")
    run_after: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
    locked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(sa.String(80))
    last_error: Mapped[str | None] = mapped_column(sa.Text)
    progress: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class AuditLog(Base):
    """[IR] audit_log. APPEND-ONLY and hash-chained per tenant: each row stores
    sha256(prev_hash || canonical row), so any edit breaks the chain (FR31, NFR12).
    Rows are written only through the SECURITY DEFINER function audit_append()."""

    __tablename__ = "audit_log"
    __table_args__ = (
        sa.Index("ix_audit_log_owner_id", "owner_lecturer_id", "id"),
        sa.Index("ix_audit_log_campaign", "campaign_id", "id"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    owner_lecturer_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"))
    actor_role: Mapped[str | None] = mapped_column(sa.String(16))
    action: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(sa.String(40))
    entity_id: Mapped[str | None] = mapped_column(sa.String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    ip: Mapped[str | None] = mapped_column(sa.String(64))
    created_at: Mapped[datetime] = created_at_col()
    prev_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class EmailOutbox(Base):
    """Durable email outbox (migration 0003). Every email is first written here inside the
    transaction of the action that caused it, so a rolled-back action never sends a message
    and a committed one is never lost, even across restarts and several API servers.

    The body and the link (which holds a one-time token) are encrypted at rest with a key
    derived from SECRET_KEY (app.core.email), and both are deleted once the message is
    sent. Row-level security: anyone may queue a message (a sign-up is anonymous), only the
    administrator and background jobs may read or change one."""

    __tablename__ = "email_outbox"
    __table_args__ = (
        enum_check("kind", EmailKind),
        enum_check("status", EmailStatus),
        sa.Index("ix_email_outbox_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    recipient: Mapped[str] = mapped_column(sa.String(320), nullable=False)
    # Role of the recipient's account, when the message is about an account (None otherwise).
    recipient_role: Mapped[str | None] = mapped_column(sa.String(16))
    subject: Mapped[str] = mapped_column(sa.String(300), nullable=False)
    kind: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    body_encrypted: Mapped[str | None] = mapped_column(sa.Text)
    link_encrypted: Mapped[str | None] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(sa.String(12), nullable=False)
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = created_at_col()
    sent_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class CampaignActivity(Base):
    """Counters of changes per campaign, read by GET /api/campaigns/{id}/pulse (migration
    0004). Written only through the SECURITY DEFINER function pf_campaign_activity_bump(),
    which app.core.events.publish() calls inside the transaction of every change."""

    __tablename__ = "campaign_activity"

    campaign_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey("campaigns.id", ondelete="CASCADE"), primary_key=True
    )
    owner_lecturer_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, sa.ForeignKey("users.id"), nullable=False)
    seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    funding_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    # Funding changes of teams listed for external investors only (FR20).
    funding_listed_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    lifecycle_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    submission_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    judge_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    results_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    settings_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    # {team_id: submission counter}: a student sees only their own team's uploads (FR6).
    team_submission_seq: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


class RateLimitHit(Base):
    """One counted attempt of a rate limiter (migration 0003), shared by every API server.

    `key_hash` is an HMAC-SHA256 of the limiter name and key (an IP address, an email or a
    user id) keyed with SECRET_KEY: the table never holds a raw address (PDPA 2010), and a
    list of student emails cannot be matched against it without the server's secret."""

    __tablename__ = "rate_limit_hits"
    __table_args__ = (
        sa.Index("ix_rate_limit_hits_lookup", "limiter", "key_hash", "hit_at"),
        sa.Index("ix_rate_limit_hits_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    limiter: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    key_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    hit_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    # hit_at + the limiter's window: the row stops counting (and may be deleted) after this.
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)


# Tables that carry owner_lecturer_id and are protected by row-level security.
TENANT_TABLES: tuple[str, ...] = (
    "campaigns",
    "rubrics",
    "rubric_criteria",
    "briefs",
    "notice_acknowledgements",
    "teams",
    "team_members",
    "submissions",
    "document_chunks",
    "probe_variants",
    "wallets",
    "ledger_entries",
    "coach_sessions",
    "coach_hints",
    "judge_runs",
    "judge_scores",
    "score_overrides",
    "awards",
    "lecturer_marks",
    "citation_audits",
)

# Tables whose rows may never be updated or deleted.
APPEND_ONLY_TABLES: tuple[str, ...] = ("ledger_entries", "judge_scores", "score_overrides", "audit_log")
