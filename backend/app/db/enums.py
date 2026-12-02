"""Enumerations shared by the ORM models, the API schemas and the services.

Every enum is stored in PostgreSQL as VARCHAR with a CHECK constraint (not a native
ENUM type), so a new value only needs a migration that rewrites one constraint.
"""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    LECTURER = "lecturer"
    STUDENT = "student"
    INVESTOR = "investor"


class CampaignStatus(StrEnum):
    """Campaign lifecycle (IR Figure 3). Every transition is triggered by the lecturer."""

    DRAFT = "draft"          # lecturer builds the campaign
    OPEN = "open"            # teams upload, Coach active
    FUNDING = "funding"      # investment window, live funding bars (uploads still allowed)
    LOCKED = "locked"        # submissions frozen, Judge runs
    REVIEW = "review"        # lecturer audits cited evidence
    PUBLISHED = "published"  # awards confirmed and announced
    ARCHIVED = "archived"    # read-only record of the semester


class ScoringMode(StrEnum):
    GRADED = "graded"                  # C = w_r * R_norm + w_f * F_norm
    SEPARATE_PRIZE = "separate_prize"  # grade = R_norm only; funding decides a distinct prize


class FundingVisibility(StrEnum):
    LIVE = "live"
    LECTURER_ONLY = "lecturer_only"
    REVEALED_AT_CLOSE = "revealed_at_close"
    HIDDEN_UNTIL_THRESHOLD = "hidden_until_threshold"


class BackerVisibility(StrEnum):
    LECTURER_ONLY = "lecturer_only"
    TEAM = "team"
    EVERYONE = "everyone"


class InvestorType(StrEnum):
    ALUMNI = "alumni"
    INDUSTRY = "industry"
    ACADEMIC = "academic"
    OTHER = "other"


class TokenPurpose(StrEnum):
    INVITE = "invite"
    VERIFY_EMAIL = "verify_email"
    RESET_PASSWORD = "reset_password"


class SourceType(StrEnum):
    RUBRIC = "rubric"
    BRIEF = "brief"
    PROPOSAL = "proposal"


class RubricStatus(StrEnum):
    PARSED = "parsed"
    CONFIRMED = "confirmed"


class ParseMethod(StrEnum):
    HEURISTIC = "heuristic"
    LLM = "llm"
    MANUAL = "manual"


class ProcessingStatus(StrEnum):
    NONE = "none"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class WalletKind(StrEnum):
    STUDENT = "student"
    INVESTOR = "investor"


class EntryType(StrEnum):
    INVEST = "INVEST"
    REVERSAL = "REVERSAL"


class TeamRole(StrEnum):
    LEAD = "lead"
    MEMBER = "member"


class CoachMode(StrEnum):
    REVIEW = "review"  # "Check my draft": which criteria are not addressed (FR9)
    ASK = "ask"        # "Explain a requirement" (FR10)


class CoachStatus(StrEnum):
    COMPLETED = "completed"
    REFUSED = "refused"  # request crossed the content boundary (FR11, FR28)
    FAILED = "failed"


class HintStatus(StrEnum):
    NOT_ADDRESSED = "not_addressed"
    THIN = "thin"
    ADDRESSED = "addressed"


class Severity(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RunPurpose(StrEnum):
    OFFICIAL = "official"
    CONSISTENCY = "consistency"
    ORDER_PROBE = "order_probe"
    LENGTH_PROBE = "length_probe"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_FOR_MODEL = "waiting_for_model"  # NFR14: queue rather than fail
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ScoreStatus(StrEnum):
    VERIFIED = "verified"    # both quotations matched the stored source text exactly
    ESCALATED = "escalated"  # no verifiable quotation after the maximum attempts -> lecturer marks it


class OverrideReason(StrEnum):
    EVIDENCE_MISREAD = "evidence_misread"
    TOO_HARSH = "too_harsh"
    TOO_LENIENT = "too_lenient"
    QUOTE_NOT_SUPPORTIVE = "quote_not_supportive"
    ESCALATED_MANUAL_MARK = "escalated_manual_mark"
    OTHER = "other"


class AwardLabel(StrEnum):
    FIRST = "1st"
    SECOND = "2nd"
    THIRD = "3rd"
    FUNDING_PRIZE = "funding_prize"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"  # provider unavailable; retried automatically (NFR14)
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobKind(StrEnum):
    INGEST_SUBMISSION = "ingest_submission"
    INGEST_RUBRIC = "ingest_rubric"
    INGEST_BRIEF = "ingest_brief"
    JUDGE_RUN = "judge_run"
    PURGE_RETENTION = "purge_retention"
    SEND_EMAIL = "send_email"  # one message of the email outbox (app/worker/email_jobs.py)
    COACH_REQUEST = "coach_request"  # one Pitch Coach request (app/services/coach.py run_request)
    EMBED_CHUNKS = "embed_chunks"  # vectors for chunks the API stored without them (app/rag/ingest.py)


class EmailKind(StrEnum):
    """What a message in the email outbox is for. The administrator's outbox view uses it
    to withhold staff password-reset links (an admin must never be able to take over a
    lecturer's account, FR1)."""

    INVITE = "invite"                  # set a password and activate the account
    VERIFY_EMAIL = "verify_email"      # prove the university address (FR5)
    RESET_PASSWORD = "reset_password"  # choose a new password
    NOTICE = "notice"                  # anything else ("you were added to a team", ...)


class EmailStatus(StrEnum):
    CONSOLE = "console"  # EMAIL_BACKEND=console: kept for the administrator, never sent
    QUEUED = "queued"    # waiting for (or retrying) delivery by the background worker
    SENT = "sent"        # delivered to the email service; body and link are deleted
    FAILED = "failed"    # gave up after the last attempt; the administrator can pass the link on


class CitationVerdict(StrEnum):
    SUPPORTS = "supports"
    PARTIAL = "partial"
    DOES_NOT_SUPPORT = "does_not_support"


class LanguageBackground(StrEnum):
    ENGLISH_FIRST = "english_first"
    ENGLISH_ADDITIONAL = "english_additional"
    PREFER_NOT = "prefer_not"


class Residency(StrEnum):
    DOMESTIC = "domestic"
    INTERNATIONAL = "international"
    PREFER_NOT = "prefer_not"


class ProbeVariantKind(StrEnum):
    ORIGINAL = "original"
    PADDED = "padded"
    TRIMMED = "trimmed"
