"""Ingestion: uploaded file -> stored original -> clean text -> chunks -> embeddings (IR 3.7.1).

    rubric    extract -> parse into criteria (lecturer reviews) -> confirm -> canonical
              text -> one chunk per criterion -> embed
    brief     extract -> one chunk per heading section -> embed
    proposal  extract (hidden text dropped) -> sanitise (instruction-like text replaced)
              -> sliding-window chunks -> embed            (runs in the background worker)

Every function works in the CALLER's session and transaction, so the caller decides the
security context (a lecturer's request, or a background job's system context) and the
whole step commits or rolls back as one unit.

THE invariant (SPEC 4.6), relied on by the evidence gate:

    document_chunks.content_text == <stored source text>[char_start:char_end]

where the stored source text is rubrics.canonical_text, briefs.source_text or
submissions.proposal_text. Offsets always refer to the normalised (and, for proposals,
sanitised) text that is stored, never to the raw upload.

Embedding is local CPU work (app.rag.embeddings), not a network call, so it may run inside
a transaction; language-model calls never do (SPEC 3).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, InvalidState
from app.core.storage import get_storage, make_key
from app.db.enums import JobKind, ParseMethod, ProcessingStatus, RubricStatus, SourceType
from app.db.models import Brief, Campaign, DocumentChunk, Rubric, RubricCriterion, Submission
from app.rag.chunking import Chunk, chunk_brief, chunk_proposal, chunk_rubric
from app.rag.embeddings import embed_passages, local_model_enabled, model_name
from app.rag.extract import extract_document
from app.rag.rubric_parser import (
    ParsedCriterion,
    ParsedRubric,
    build_canonical,
    parse_rubric,
    proportional_weights,
    rubric_quality_report,
)
from app.rag.sanitize import sanitize_text
from app.rag.text import normalize_text, word_count
from app.worker.queue import enqueue

MAX_CRITERIA = 30
MAX_SCORE_LIMIT = 1000


# =============================================================================
# Shared helpers
# =============================================================================
async def advisory_lock(session: AsyncSession, key: str) -> None:
    """Serialise version numbering per campaign/team for the rest of the transaction, so
    two simultaneous uploads cannot both take version N+1 (FR7, FR8)."""
    await session.execute(sql_text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


async def _embedded_chunks(
    chunks: list[Chunk],
    *,
    owner_lecturer_id: uuid.UUID,
    campaign_id: uuid.UUID,
    source_type: str,
    source_id: uuid.UUID,
    criterion_ids: dict[str, uuid.UUID] | None = None,
) -> list[DocumentChunk]:
    # In the worker the vectors are computed here. In the API process (which never loads the
    # embedding model) they stay empty and queue_missing_embeddings() asks the worker for them.
    vectors: list[list[float] | None] = (
        list(await embed_passages([chunk.text for chunk in chunks])) if local_model_enabled() else [None] * len(chunks)
    )
    return [
        DocumentChunk(
            owner_lecturer_id=owner_lecturer_id,
            campaign_id=campaign_id,
            source_type=source_type,
            source_id=source_id,
            criterion_id=(criterion_ids or {}).get(chunk.key or ""),
            chunk_index=chunk.index,
            heading=chunk.heading,
            content_text=chunk.text,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
            token_count=chunk.token_count,
            embedding=vector,
            embedding_model=model_name() if vector is not None else None,
        )
        for chunk, vector in zip(chunks, vectors, strict=True)
    ]


async def queue_missing_embeddings(
    session: AsyncSession, rows: Sequence[DocumentChunk], *, campaign_id: uuid.UUID, owner_lecturer_id: uuid.UUID
) -> int:
    """Chunks stored without vectors: one `embed_chunks` job per source for the worker (a few
    seconds later). Until then retrieval still finds them by keywords (hybrid search), and
    vector search skips them (embedding IS NULL). Returns how many jobs were queued."""
    sources = sorted({row.source_id for row in rows if row.embedding is None}, key=str)
    for source_id in sources:
        await enqueue(
            session, JobKind.EMBED_CHUNKS, {"source_id": source_id},
            campaign_id=campaign_id, owner_lecturer_id=owner_lecturer_id, max_attempts=5,
        )
    return len(sources)


async def embed_missing_chunks(session: AsyncSession, source_ids: Sequence[uuid.UUID]) -> int:
    """Compute the vectors still missing for these sources (the worker: the `embed_chunks`
    job, and the Judge before it scores, so retrieval never depends on job order). Rows
    another worker is embedding right now are skipped. Returns how many were embedded."""
    if not source_ids:
        return 0
    rows = list(
        (
            await session.execute(
                select(DocumentChunk)
                .where(DocumentChunk.source_id.in_(list(source_ids)), DocumentChunk.embedding.is_(None))
                .order_by(DocumentChunk.source_id, DocumentChunk.chunk_index)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    if not rows:
        return 0
    vectors = await embed_passages([row.content_text for row in rows])
    for row, vector in zip(rows, vectors, strict=True):
        row.embedding, row.embedding_model = vector, model_name()
    await session.flush()
    return len(rows)


async def _extract(data: bytes, filename: str, mime: str | None) -> Any:
    # CPU-bound parsing of PDF/DOCX runs in a thread so the event loop keeps serving others.
    return await asyncio.to_thread(extract_document, data, filename, mime)


async def _store(prefix: str, campaign_id: uuid.UUID, filename: str, data: bytes, mime: str | None) -> str:
    # The key is generated by the server; the user's filename only contributes its extension.
    key = make_key(prefix, campaign_id, filename=filename)
    await get_storage().put(key, data, mime)
    return key


def _invalid(message: str, field: str) -> AppError:
    return AppError(message, code="VALIDATION_ERROR", field=field, status_code=422)


# =============================================================================
# Rubric
# =============================================================================
async def ingest_rubric_upload(
    session: AsyncSession,
    *,
    campaign: Campaign,
    data: bytes,
    filename: str,
    mime: str | None,
    uploaded_by: uuid.UUID | None,
) -> Rubric:
    """Store the uploaded rubric and create a new PARSED version for the lecturer to review."""
    doc = await _extract(data, filename, mime)
    key = await _store("rubrics", campaign.id, filename, data, doc.mime)
    extra = {"hidden_text_removed": doc.hidden_removed_chars, "extract_warnings": doc.warnings}
    return await _create_rubric(
        session, campaign, doc.text, filename=filename, storage_key=key, mime=doc.mime, uploaded_by=uploaded_by, extra=extra
    )


async def ingest_rubric_text(
    session: AsyncSession,
    *,
    campaign: Campaign,
    text: str,
    uploaded_by: uuid.UUID | None = None,
    filename: str | None = None,
) -> Rubric:
    """Create a parsed rubric version from plain text (tests and scripts)."""
    return await _create_rubric(
        session, campaign, normalize_text(text), filename=filename, storage_key=None, mime="text/plain",
        uploaded_by=uploaded_by, extra={},
    )


async def _create_rubric(
    session: AsyncSession,
    campaign: Campaign,
    source_text: str,
    *,
    filename: str | None,
    storage_key: str | None,
    mime: str | None,
    uploaded_by: uuid.UUID | None,
    extra: dict[str, Any],
) -> Rubric:
    await advisory_lock(session, f"rubric:{campaign.id}")
    version = await _next_version(session, Rubric, campaign.id)
    # Exactly one current version per campaign (partial unique index uq_rubrics_current).
    await session.execute(
        update(Rubric).where(Rubric.campaign_id == campaign.id, Rubric.is_current.is_(True)).values(is_current=False)
    )
    parsed = parse_rubric(source_text)
    rubric = Rubric(
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        version_no=version,
        is_current=True,
        source_filename=filename,
        storage_key=storage_key,
        mime_type=mime,
        source_text=source_text,
        status=RubricStatus.PARSED.value,
        parse_method=ParseMethod.HEURISTIC.value,
        uploaded_by=uploaded_by,
        quality_report={},
    )
    session.add(rubric)
    await session.flush()
    await _write_criteria(session, rubric, parsed.criteria)
    rubric.quality_report = _quality(parsed.criteria, parsed, extra)
    await session.flush()
    return rubric


async def _next_version(session: AsyncSession, model: Any, campaign_id: uuid.UUID) -> int:
    current = await session.scalar(select(func.max(model.version_no)).where(model.campaign_id == campaign_id))
    return int(current or 0) + 1


def _quality(criteria: list[ParsedCriterion], parsed: ParsedRubric | None, extra: dict[str, Any]) -> dict[str, Any]:
    report = rubric_quality_report(criteria)
    report["parse_quality"] = parsed.quality if parsed else None
    report["parse_warnings"] = parsed.warnings if parsed else []
    # Where each criterion was found in the upload, so the review screen can highlight it.
    report["source_spans"] = {
        c.code: [c.source_start, c.source_end] for c in criteria if c.source_start is not None
    }
    return {**report, **extra}


async def _write_criteria(session: AsyncSession, rubric: Rubric, criteria: list[ParsedCriterion]) -> None:
    await session.execute(delete(RubricCriterion).where(RubricCriterion.rubric_id == rubric.id))
    for position, criterion in enumerate(criteria, start=1):
        session.add(
            RubricCriterion(
                rubric_id=rubric.id,
                campaign_id=rubric.campaign_id,
                owner_lecturer_id=rubric.owner_lecturer_id,
                code=criterion.code,
                title=criterion.title,
                descriptor_text=criterion.descriptor,
                # Offsets are only meaningful in the CANONICAL text, built at confirmation.
                char_start=None,
                char_end=None,
                max_score=criterion.max_score,
                weight=criterion.weight,
                position=position,
                levels=criterion.levels,
            )
        )
    await session.flush()


def _require_parsed(rubric: Rubric) -> None:
    if rubric.status != RubricStatus.PARSED:
        raise InvalidState(
            "This rubric has already been confirmed, so its criteria can no longer change. "
            "Upload a new version of the rubric instead.",
            code="RUBRIC_CONFIRMED",
        )


def validate_criteria(criteria: list[dict[str, Any]]) -> list[ParsedCriterion]:
    """Check lecturer-edited criteria and fill in missing weights (proportional to marks)."""
    if not criteria:
        raise _invalid("Add at least one criterion.", "criteria")
    if len(criteria) > MAX_CRITERIA:
        raise _invalid(f"A rubric can have at most {MAX_CRITERIA} criteria.", "criteria")
    seen: set[str] = set()
    result: list[ParsedCriterion] = []
    for i, item in enumerate(criteria):
        code = str(item.get("code") or "").strip().upper()
        title = " ".join(str(item.get("title") or "").split())
        descriptor = normalize_text(str(item.get("descriptor") or ""))
        max_score = float(item.get("max_score") or 0)
        weight = item.get("weight")
        if not code or len(code) > 12:
            raise _invalid("Every criterion needs a short code (up to 12 characters), e.g. C1.", f"criteria[{i}].code")
        if code in seen:
            raise _invalid(f"The code {code} is used twice. Give each criterion its own code.", f"criteria[{i}].code")
        if not title or len(title) > 200:
            raise _invalid(f"Criterion {code} needs a title of up to 200 characters.", f"criteria[{i}].title")
        if not 0 < max_score <= MAX_SCORE_LIMIT:
            raise _invalid(
                f"The maximum score of {code} must be more than 0 and at most {MAX_SCORE_LIMIT}.", f"criteria[{i}].max_score"
            )
        if weight is not None and not 0 <= float(weight) <= 1:
            raise _invalid(f"The weight of {code} must be between 0 and 1 (25% = 0.25).", f"criteria[{i}].weight")
        seen.add(code)
        result.append(
            ParsedCriterion(
                code=code,
                title=title,
                descriptor=descriptor,
                max_score=max_score,
                weight=float(weight) if weight is not None else -1.0,
                levels=list(item.get("levels") or []),
            )
        )
    if any(c.weight < 0 for c in result):
        # Any weight left blank: weights follow the maximum marks (same rule as the parser).
        for criterion, weight in zip(result, proportional_weights([c.max_score for c in result]), strict=True):
            criterion.weight = weight
    return result


async def replace_criteria(
    session: AsyncSession, rubric: Rubric, criteria: list[dict[str, Any]], *, method: str = ParseMethod.MANUAL.value,
    parsed: ParsedRubric | None = None,
) -> Rubric:
    """Replace a PARSED rubric's criteria (lecturer edits, or a re-parse)."""
    _require_parsed(rubric)
    checked = validate_criteria(criteria)
    await _write_criteria(session, rubric, checked)
    keep = {k: v for k, v in (rubric.quality_report or {}).items() if k in ("hidden_text_removed", "extract_warnings")}
    if parsed is not None:
        # Keep the parser's source spans (the re-parse found them in the uploaded text).
        for criterion, found in zip(checked, parsed.criteria, strict=False):
            criterion.source_start, criterion.source_end = found.source_start, found.source_end
    rubric.quality_report = _quality(checked, parsed, keep)
    rubric.parse_method = method
    await session.flush()
    return rubric


async def load_criteria(session: AsyncSession, rubric_id: uuid.UUID) -> list[RubricCriterion]:
    rows = await session.execute(
        select(RubricCriterion).where(RubricCriterion.rubric_id == rubric_id).order_by(RubricCriterion.position)
    )
    return list(rows.scalars().all())


async def confirm_rubric(session: AsyncSession, rubric: Rubric, *, confirmed_by: uuid.UUID | None = None) -> Rubric:
    """Freeze the criteria: build the canonical text, set every criterion's descriptor span
    and index one chunk per criterion (FR4, FR24).

    After this the database refuses any change to canonical_text (trg_rubric_guard), so
    every Judge quotation can be checked against the exact text the lecturer approved."""
    _require_parsed(rubric)
    criteria = await load_criteria(session, rubric.id)
    _check_confirmable(criteria)
    canonical, blocks = build_canonical(criteria)
    for criterion, block in zip(criteria, blocks, strict=True):
        criterion.char_start = block["descriptor_start"]
        criterion.char_end = block["descriptor_end"]
        criterion.descriptor_text = canonical[block["descriptor_start"]:block["descriptor_end"]]
    rubric.canonical_text = canonical
    rubric.status = RubricStatus.CONFIRMED.value
    rubric.confirmed_by = confirmed_by
    rubric.confirmed_at = datetime.now(UTC)
    rubric.quality_report = {**(rubric.quality_report or {}), **rubric_quality_report(criteria)}
    await session.flush()

    chunks = chunk_rubric(canonical, [(b["code"], b["block_start"], b["descriptor_end"]) for b in blocks])
    rows = await _embedded_chunks(
        chunks,
        owner_lecturer_id=rubric.owner_lecturer_id,
        campaign_id=rubric.campaign_id,
        source_type=SourceType.RUBRIC.value,
        source_id=rubric.id,
        criterion_ids={c.code: c.id for c in criteria},
    )
    # Only the newest confirmed rubric is searchable: older versions' chunks would let the
    # Coach quote wording that no longer applies.
    await session.execute(
        delete(DocumentChunk).where(
            DocumentChunk.campaign_id == rubric.campaign_id, DocumentChunk.source_type == SourceType.RUBRIC.value
        )
    )
    session.add_all(rows)
    await session.flush()
    await queue_missing_embeddings(
        session, rows, campaign_id=rubric.campaign_id, owner_lecturer_id=rubric.owner_lecturer_id
    )
    return rubric


def _check_confirmable(criteria: list[RubricCriterion]) -> None:
    if not criteria:
        raise _invalid("The rubric has no criteria. Add at least one before confirming.", "criteria")
    for criterion in criteria:
        if not normalize_text(criterion.descriptor_text or ""):
            raise _invalid(
                f"{criterion.code} has no description. The AI Judge can only quote wording that is in the rubric.",
                "criteria",
            )
    total = sum(float(c.weight) for c in criteria)
    if abs(total - 1) > 0.001:
        raise _invalid(
            f"The weights add up to {round(total * 100, 2)}%. Make them add up to 100% before confirming.", "criteria"
        )


# =============================================================================
# Brief
# =============================================================================
async def ingest_brief_upload(
    session: AsyncSession,
    *,
    campaign: Campaign,
    data: bytes,
    filename: str,
    mime: str | None,
    uploaded_by: uuid.UUID | None,
) -> Brief:
    doc = await _extract(data, filename, mime)
    key = await _store("briefs", campaign.id, filename, data, doc.mime)
    return await _create_brief(
        session, campaign, doc.text, filename=filename, storage_key=key, mime=doc.mime, uploaded_by=uploaded_by
    )


async def ingest_brief_text(
    session: AsyncSession, *, campaign: Campaign, text: str, uploaded_by: uuid.UUID | None = None,
    filename: str | None = None,
) -> Brief:
    return await _create_brief(
        session, campaign, normalize_text(text), filename=filename, storage_key=None, mime="text/plain",
        uploaded_by=uploaded_by,
    )


async def _create_brief(
    session: AsyncSession,
    campaign: Campaign,
    source_text: str,
    *,
    filename: str | None,
    storage_key: str | None,
    mime: str | None,
    uploaded_by: uuid.UUID | None,
) -> Brief:
    if not source_text.strip():
        raise _invalid("The brief has no text.", "file")
    await advisory_lock(session, f"brief:{campaign.id}")
    version = await _next_version(session, Brief, campaign.id)
    await session.execute(
        update(Brief).where(Brief.campaign_id == campaign.id, Brief.is_current.is_(True)).values(is_current=False)
    )
    brief = Brief(
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        version_no=version,
        is_current=True,
        source_filename=filename,
        storage_key=storage_key,
        mime_type=mime,
        source_text=source_text,
        status=ProcessingStatus.READY.value,
        uploaded_by=uploaded_by,
    )
    session.add(brief)
    await session.flush()
    rows = await _embedded_chunks(
        chunk_brief(source_text),
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        source_type=SourceType.BRIEF.value,
        source_id=brief.id,
    )
    # Only the current brief is searchable by the Coach.
    await session.execute(
        delete(DocumentChunk).where(
            DocumentChunk.campaign_id == campaign.id, DocumentChunk.source_type == SourceType.BRIEF.value
        )
    )
    session.add_all(rows)
    await session.flush()
    await queue_missing_embeddings(
        session, rows, campaign_id=campaign.id, owner_lecturer_id=campaign.owner_lecturer_id
    )
    return brief


# =============================================================================
# Proposal (background worker)
# =============================================================================
async def ingest_proposal(
    session: AsyncSession, submission: Submission, data: bytes, filename: str, mime: str | None
) -> Submission:
    """Extract, sanitise, chunk and embed one proposal version (NFR7, IR 3.7.1).

    A document that cannot be read (scanned PDF, wrong format, everything hidden) is not
    an error of the job: the version is marked `failed` with a plain-English reason the
    team sees next to the upload, and they can upload a fixed file."""
    try:
        doc = await _extract(data, filename, mime)
    except AppError as exc:
        return await _fail(session, submission, exc.message)
    sanitised = sanitize_text(doc.text)
    if not sanitised.text.strip():
        return await _fail(session, submission, "No readable text was left in this document after checking it.")
    chunks = chunk_proposal(sanitised.text)
    rows = await _embedded_chunks(
        chunks,
        owner_lecturer_id=submission.owner_lecturer_id,
        campaign_id=submission.campaign_id,
        source_type=SourceType.PROPOSAL.value,
        source_id=submission.id,
    )
    await session.execute(
        delete(DocumentChunk).where(
            DocumentChunk.source_type == SourceType.PROPOSAL.value, DocumentChunk.source_id == submission.id
        )
    )
    # Text and status change in ONE update: once `ready`, the DB trigger freezes the text
    # because Judge scores point at offsets inside it.
    submission.proposal_text = sanitised.text
    submission.proposal_word_count = word_count(sanitised.text)
    submission.proposal_status = ProcessingStatus.READY.value
    submission.proposal_error = None
    submission.sanitisation = {
        "hidden_text_removed": doc.hidden_removed_chars,
        "hidden_by_reason": doc.hidden_by_reason,
        "hidden_samples": doc.hidden_samples,
        "injection_spans": sanitised.spans,
        "flags": sanitised.flags,
        "warnings": doc.warnings,
        # Invisible Unicode removed by normalisation, by kind (format_characters, bidi_controls,
        # tag_characters, variation_selectors). Bidi controls and tags have no place in a
        # proposal and are a known way to hide instructions from a reader (NFR7).
        "invisible_characters": doc.invisible_chars,
    }
    session.add_all(rows)
    await session.flush()
    await queue_missing_embeddings(  # nothing to queue in the worker, which embeds at once
        session, rows, campaign_id=submission.campaign_id, owner_lecturer_id=submission.owner_lecturer_id
    )
    return submission


async def _fail(session: AsyncSession, submission: Submission, message: str) -> Submission:
    submission.proposal_status = ProcessingStatus.FAILED.value
    submission.proposal_error = message
    await session.flush()
    return submission


async def copy_proposal_chunks(session: AsyncSession, from_submission_id: uuid.UUID, to_submission_id: uuid.UUID) -> int:
    """Re-use the chunks (and embeddings) of an unchanged proposal for a new version (e.g.
    only the slides changed). Done inside PostgreSQL: nothing is re-embedded. The copied
    offsets stay valid because the new version stores the same proposal_text."""
    result = await session.execute(
        sql_text(
            """
            INSERT INTO document_chunks (id, owner_lecturer_id, campaign_id, source_type, source_id, criterion_id,
                                         chunk_index, heading, content_text, char_start, char_end, token_count,
                                         embedding, embedding_model)
            SELECT gen_random_uuid(), owner_lecturer_id, campaign_id, source_type, :to_id, criterion_id,
                   chunk_index, heading, content_text, char_start, char_end, token_count, embedding, embedding_model
              FROM document_chunks
             WHERE source_type = 'proposal' AND source_id = :from_id
            """
        ),
        {"from_id": from_submission_id, "to_id": to_submission_id},
    )
    return result.rowcount or 0


__all__ = [
    "advisory_lock",
    "confirm_rubric",
    "copy_proposal_chunks",
    "embed_missing_chunks",
    "ingest_brief_text",
    "ingest_brief_upload",
    "ingest_proposal",
    "ingest_rubric_text",
    "ingest_rubric_upload",
    "load_criteria",
    "queue_missing_embeddings",
    "replace_criteria",
    "validate_criteria",
]
