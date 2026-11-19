"""Hybrid retrieval over document_chunks (IR 3.7.2, SPEC 4.6).

Two retrievers look at the same chunks:

    vector   pgvector cosine distance between the query embedding and each chunk
             (finds paraphrases: "how we make money" ~ "revenue model")
    lexical  PostgreSQL full-text search with ts_rank_cd
             (finds exact terms the embedding blurs: "break-even", "TAM", "GDPR")

and Reciprocal Rank Fusion combines their RANKINGS (not their scores, which are on
different scales):

    rrf(chunk) = sum over retrievers of 1 / (k + rank),  k = settings.rrf_k (60)

The retrieval benchmark (app/evaluation/retrieval_benchmark.py) compares the three modes.

Security: the queries run in the CALLER's session, so row-level security applies. A
student's Coach request can only ever retrieve rows their context may read, and callers
narrow further with `source_ids` (e.g. only their own team's submission).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.rag.embeddings import embed_query, vector_literal

MODES = ("vector", "lexical", "hybrid")
CANDIDATES_PER_RETRIEVER = 30  # each retriever proposes this many before fusion
MAX_LEXICAL_TERMS = 64
_TERM = re.compile(r"[A-Za-z0-9]+")
# websearch_to_tsquery treats these words as operators; they are stop words anyway.
_OPERATOR_WORDS = frozenset({"or", "and", "not"})


@dataclass(frozen=True)
class RetrievedChunk:
    id: uuid.UUID
    source_id: uuid.UUID
    criterion_id: uuid.UUID | None
    chunk_index: int
    text: str
    char_start: int
    char_end: int
    score: float               # cosine similarity, ts_rank_cd or RRF score (by mode)
    vector_rank: int | None    # 1-based rank in the vector list, None if not proposed
    lexical_rank: int | None   # 1-based rank in the full-text list, None if not proposed


def lexical_query(query: str) -> str:
    """Turn free text into an OR query for websearch_to_tsquery.

    Why OR: retrieval queries are whole criterion descriptors or student questions. With
    the default AND semantics a chunk would have to contain EVERY word of a 40-word
    descriptor and nothing would match; ranking by ts_rank_cd over an OR query rewards
    chunks that contain more (and denser) query terms instead. websearch_to_tsquery never
    raises a syntax error, so user text cannot break the SQL."""
    seen: dict[str, None] = {}
    for term in _TERM.findall(query.lower()):
        if term not in _OPERATOR_WORDS:
            seen.setdefault(term, None)
    return " or ".join(list(seen)[:MAX_LEXICAL_TERMS])


def _filters(source_ids: list[uuid.UUID] | None) -> str:
    clause = "campaign_id = :campaign_id AND source_type = :source_type"
    if source_ids is not None:
        clause += " AND source_id = ANY(:source_ids)"
    return clause


async def _vector_candidates(
    session: AsyncSession, params: dict[str, Any], source_ids: list[uuid.UUID] | None, vector: list[float]
) -> list[Any]:
    # MATERIALIZED forces "filter first, then rank exactly". Without it the planner may use
    # the global HNSW index, which returns only ~40 nearest chunks of the WHOLE table before
    # the campaign filter is applied - and could return nothing for a small campaign.
    # A campaign's corpus is small (hundreds of chunks), so an exact scan is cheap.
    sql = f"""
        WITH scoped AS MATERIALIZED (
            SELECT id, source_id, criterion_id, chunk_index, content_text, char_start, char_end, embedding
              FROM document_chunks
             WHERE {_filters(source_ids)} AND embedding IS NOT NULL
        )
        SELECT id, source_id, criterion_id, chunk_index, content_text, char_start, char_end,
               1 - (embedding <=> CAST(:q AS vector)) AS score
          FROM scoped
         ORDER BY embedding <=> CAST(:q AS vector), chunk_index
         LIMIT :n
    """
    rows = await session.execute(text(sql), {**params, "q": vector_literal(vector)})
    return list(rows.all())


async def _lexical_candidates(
    session: AsyncSession, params: dict[str, Any], source_ids: list[uuid.UUID] | None, query: str
) -> list[Any]:
    terms = lexical_query(query)
    if not terms:
        return []
    # Normalisation 1 divides the rank by 1 + log(length) so long chunks do not win just
    # by containing more words.
    sql = f"""
        SELECT id, source_id, criterion_id, chunk_index, content_text, char_start, char_end,
               ts_rank_cd(tsv, websearch_to_tsquery('english', :q), 1) AS score
          FROM document_chunks
         WHERE {_filters(source_ids)} AND tsv @@ websearch_to_tsquery('english', :q)
         ORDER BY score DESC, chunk_index
         LIMIT :n
    """
    rows = await session.execute(text(sql), {**params, "q": terms})
    return list(rows.all())


def _chunk(row: Any, score: float, vector_rank: int | None, lexical_rank: int | None) -> RetrievedChunk:
    return RetrievedChunk(
        id=row.id,
        source_id=row.source_id,
        criterion_id=row.criterion_id,
        chunk_index=row.chunk_index,
        text=row.content_text,
        char_start=row.char_start,
        char_end=row.char_end,
        score=round(float(score), 6),
        vector_rank=vector_rank,
        lexical_rank=lexical_rank,
    )


def fuse(vector_rows: list[Any], lexical_rows: list[Any], k: int, top_k: int) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion of the two candidate lists."""
    by_id: dict[uuid.UUID, Any] = {}
    v_rank: dict[uuid.UUID, int] = {}
    l_rank: dict[uuid.UUID, int] = {}
    for rank, row in enumerate(vector_rows, start=1):
        by_id.setdefault(row.id, row)
        v_rank[row.id] = rank
    for rank, row in enumerate(lexical_rows, start=1):
        by_id.setdefault(row.id, row)
        l_rank[row.id] = rank

    def rrf(chunk_id: uuid.UUID) -> float:
        return sum(1.0 / (k + ranks[chunk_id]) for ranks in (v_rank, l_rank) if chunk_id in ranks)

    # Ties (same fused score) fall back to document order, so results are deterministic.
    ordered = sorted(by_id, key=lambda cid: (-rrf(cid), by_id[cid].chunk_index))
    return [_chunk(by_id[cid], rrf(cid), v_rank.get(cid), l_rank.get(cid)) for cid in ordered[:top_k]]


async def retrieve(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    source_type: str,
    query: str,
    source_ids: list[uuid.UUID] | None = None,
    top_k: int | None = None,
    mode: str | None = None,
    query_embedding: list[float] | None = None,
) -> list[RetrievedChunk]:
    """The `top_k` chunks of one source type (rubric | brief | proposal) that best match
    `query`, best first.

    mode defaults to settings.retrieval_mode, top_k to settings.retrieval_top_k. Pass
    `query_embedding` when the caller has already embedded the query (e.g. outside its
    transaction) to avoid encoding it twice."""
    mode = mode or settings.retrieval_mode
    if mode not in MODES:
        raise ValueError(f"unknown retrieval mode {mode!r}; expected one of {MODES}")
    top_k = settings.retrieval_top_k if top_k is None else top_k
    if top_k <= 0 or not query.strip() or source_ids == []:
        return []
    candidates = max(top_k, CANDIDATES_PER_RETRIEVER)
    params: dict[str, Any] = {"campaign_id": campaign_id, "source_type": str(source_type), "n": candidates}
    if source_ids is not None:
        params["source_ids"] = list(source_ids)

    vector_rows: list[Any] = []
    lexical_rows: list[Any] = []
    if mode in ("vector", "hybrid"):
        vector = query_embedding if query_embedding is not None else await embed_query(query)
        vector_rows = await _vector_candidates(session, params, source_ids, vector)
    if mode in ("lexical", "hybrid"):
        lexical_rows = await _lexical_candidates(session, params, source_ids, query)

    if mode == "vector":
        return [_chunk(row, row.score, rank, None) for rank, row in enumerate(vector_rows[:top_k], start=1)]
    if mode == "lexical":
        return [_chunk(row, row.score, None, rank) for rank, row in enumerate(lexical_rows[:top_k], start=1)]
    return fuse(vector_rows, lexical_rows, settings.rrf_k, top_k)


__all__ = ["MODES", "RetrievedChunk", "fuse", "lexical_query", "retrieve"]
