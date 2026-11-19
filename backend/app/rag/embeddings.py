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
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from app.config import settings

log = logging.getLogger("pitchfund.embeddings")

_lock = threading.Lock()
_model: Any = None  # fastembed.TextEmbedding once loaded


class EmbeddingDimensionError(RuntimeError):
    """The configured model does not produce vectors of settings.embedding_dim."""


def model_name() -> str:
    """Recorded on every chunk (document_chunks.embedding_model) so a later model change
    can be detected and the corpus re-embedded (NFR13 reproducibility)."""
    return settings.embedding_model


def is_loaded() -> bool:
    return _model is not None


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
    return next(iter(model.query_embed(text))).tolist()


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
    "EmbeddingDimensionError",
    "embed_passages",
    "embed_query",
    "is_loaded",
    "model_name",
    "vector_literal",
    "warmup",
]
