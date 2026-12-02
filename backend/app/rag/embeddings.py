"""Local sentence embeddings for the retrieval corpus (IR 2.4.6, SPEC 4.6).

Why local (fastembed + ONNX) instead of an embedding API: student proposals never leave
the server just to be indexed (data minimisation, NFR11), indexing works with the
"offline" AI preset, and the model is free. BAAI/bge-small-en-v1.5 produces 384-d vectors,
the width of document_chunks.embedding (settings.embedding_dim).

The model is loaded ONCE per process (a lazy, thread-safe singleton: the first upload
pays ~1-2 s to load it, later calls reuse it) and every call runs in a worker thread
(`asyncio.to_thread`), so encoding a proposal never blocks the event loop that serves
other users.

    passages  -> embed_passages(texts)   (chunks being indexed)
    questions -> embed_query(text)       (what retrieval searches with)

Some models encode queries and passages differently (asymmetric retrieval), which is why
the two entry points are kept separate even where the model treats them alike.

Query instruction (BGE)
-----------------------
The BGE English models were trained with the instruction "Represent this sentence for
searching relevant passages: " in front of SHORT queries; fastembed's query_embed does not
add it. Whether PitchFund adds it was decided with the retrieval benchmark
(app/evaluation/retrieval_benchmark.py, "query instruction" section of the saved results):
USE_QUERY_INSTRUCTION is True only if it did not hurt. It never applies to the Judge's
criterion queries, which are long descriptors, only to queries of up to
SHORT_QUERY_MAX_WORDS words (for example a student's question to the Coach). The choice is
recorded on every judging run (retrieval_params["query_instruction"], NFR13).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from app.config import settings
from app.rag.text import word_count

log = logging.getLogger("pitchfund.embeddings")

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
SHORT_QUERY_MAX_WORDS = 30
# Decided by the retrieval benchmark (30 Nov 2026, app/evaluation/results): for short queries
# the instruction lowered Recall@4 of vector search (0.833 -> 0.792) and changed nothing else
# (hybrid, the production mode, was identical), so it is NOT added.
USE_QUERY_INSTRUCTION = False

_lock = threading.Lock()
_model: Any = None  # fastembed.TextEmbedding once loaded

# WHICH process computes vectors. The model takes about 250 MB of memory, so on a small server
# (1 GiB) it must exist once only: in the background worker, which calls enable_local_model()
# at start. The API process stores new chunks WITHOUT vectors and queues an `embed_chunks` job
# (app/rag/ingest.py), so it never loads the model and stays small (also on AWS Lambda).
_local_model = False


def enable_local_model() -> None:
    """This process may compute embeddings itself (the worker, the tests, offline scripts)."""
    global _local_model
    _local_model = True


def local_model_enabled() -> bool:
    return _local_model


class EmbeddingDimensionError(RuntimeError):
    """The configured model does not produce vectors of settings.embedding_dim."""


def model_name() -> str:
    """Recorded on every chunk (document_chunks.embedding_model) so a later model change
    can be detected and the corpus re-embedded (NFR13 reproducibility)."""
    return settings.embedding_model


def is_loaded() -> bool:
    return _model is not None


def uses_query_instruction(model: str | None = None) -> bool:
    """True when short queries get the BGE instruction (only BGE English models know it)."""
    name = (model or settings.embedding_model).lower()
    return USE_QUERY_INSTRUCTION and "bge-" in name and "-en" in name


def query_text(text: str, model: str | None = None) -> str:
    """The text that is embedded for a retrieval query."""
    if uses_query_instruction(model) and word_count(text) <= SHORT_QUERY_MAX_WORDS:
        return BGE_QUERY_INSTRUCTION + text
    return text


def query_instruction_policy() -> str | None:
    """What is recorded on a judging run (NFR13): None, or which queries got the instruction."""
    return f"bge-instruction-for-queries-up-to-{SHORT_QUERY_MAX_WORDS}-words" if uses_query_instruction() else None


def _load() -> Any:
    """Load the model once. Double-checked locking: concurrent first calls from several
    threads must not each load a 130 MB model."""
    global _model
    if _model is not None:
        return _model
    with _lock:
        if _model is None:
            from fastembed import TextEmbedding  # heavy import: only when first needed

            log.info("loading embedding model %s", settings.embedding_model)
            model = TextEmbedding(settings.embedding_model, cache_dir=settings.embedding_cache_dir)
            probe = next(iter(model.passage_embed(["dimension check"])))
            if len(probe) != settings.embedding_dim:
                # The pgvector column has a fixed width; storing other vectors would fail
                # later, far from the cause. Fail loudly here instead.
                raise EmbeddingDimensionError(
                    f"Embedding model {settings.embedding_model} produces {len(probe)}-d vectors, "
                    f"but the database expects {settings.embedding_dim}-d (EMBEDDING_DIM)."
                )
            _model = model
    return _model


def _passages_sync(texts: list[str]) -> list[list[float]]:
    model = _load()
    return [vector.tolist() for vector in model.passage_embed(texts)]


def _query_sync(text: str) -> list[float]:
    model = _load()
    return next(iter(model.query_embed(query_text(text)))).tolist()


async def embed_passages(texts: list[str]) -> list[list[float]]:
    """Vectors for corpus chunks, in the same order as `texts`."""
    if not texts:
        return []
    return await asyncio.to_thread(_passages_sync, list(texts))


async def embed_query(text: str) -> list[float]:
    """Vector for one retrieval query."""
    return await asyncio.to_thread(_query_sync, text)


async def warmup() -> None:
    """Load the model ahead of the first upload (called at worker start-up)."""
    await asyncio.to_thread(_load)


def vector_literal(vector: list[float]) -> str:
    """pgvector's text format '[0.1,0.2,...]', for CAST(:q AS vector) parameters."""
    return "[" + ",".join(f"{value:.7g}" for value in vector) + "]"


__all__ = [
    "BGE_QUERY_INSTRUCTION",
    "EmbeddingDimensionError",
    "embed_passages",
    "embed_query",
    "enable_local_model",
    "is_loaded",
    "local_model_enabled",
    "model_name",
    "query_instruction_policy",
    "query_text",
    "uses_query_instruction",
    "vector_literal",
    "warmup",
]
