"""The API never loads the embedding model (it takes ~250 MB on a 1 GiB server): chunks it
stores (rubric, brief, evaluation variants) get their vectors from an `embed_chunks` job in
the worker. Until then keyword search still finds them and vector search skips them."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

from app.db.models import Campaign, DocumentChunk
from app.db.session import SecurityContext, tenant_session
from app.rag import embeddings, ingest
from app.rag.retrieval import retrieve
from app.worker.runner import run_pending_jobs

BRIEF = (
    "# Assignment brief\n\nWrite a venture proposal for a student business.\n\n## Supplier\n\n"
    "Name the main supplier of your ingredients and explain why you chose them.\n\n## Deadline\n\n"
    "Submit by week 12."
)


@pytest.fixture
def api_process(monkeypatch: Any) -> None:
    """Behave like the API process: no local embedding model."""
    monkeypatch.setattr(embeddings, "_local_model", False)


async def test_the_api_stores_chunks_without_vectors_and_the_worker_fills_them(factory, owner_db, api_process):
    lecturer = await factory.user("lecturer")
    campaign_id = await factory.campaign(lecturer["id"], status="open")
    async with tenant_session(SecurityContext.system([lecturer["id"]])) as session:
        campaign = await session.get(Campaign, campaign_id)
        await ingest.ingest_brief_text(session, campaign=campaign, text=BRIEF)

    rows = await owner_db.fetch("SELECT embedding IS NULL AS empty, embedding_model FROM document_chunks")
    assert rows and all(r["empty"] and r["embedding_model"] is None for r in rows)
    job = await owner_db.fetchrow("SELECT kind, payload::text AS payload FROM jobs")
    assert job["kind"] == "embed_chunks" and "source_id" in job["payload"]

    # Before the job: keyword search still finds the brief; vector search skips the empty rows.
    async with tenant_session(SecurityContext.system([lecturer["id"]])) as session:
        found = await retrieve(session, campaign_id=campaign_id, source_type="brief", query="main supplier", mode="lexical")
        assert found and "supplier" in found[0].text.lower()
        assert await retrieve(session, campaign_id=campaign_id, source_type="brief", query="supplier",
                              mode="vector", query_embedding=[0.1] * 384) == []

    assert await run_pending_jobs() == 1  # the worker's embed_chunks job
    rows = await owner_db.fetch("SELECT embedding IS NULL AS empty, embedding_model FROM document_chunks")
    assert rows and not any(r["empty"] for r in rows) and all(r["embedding_model"] for r in rows)
    assert await owner_db.fetchval("SELECT status FROM jobs") == "done"


async def test_embedding_missing_chunks_is_idempotent(factory, owner_db, api_process):
    lecturer = await factory.user("lecturer")
    campaign_id = await factory.campaign(lecturer["id"], status="open")
    async with tenant_session(SecurityContext.system([lecturer["id"]])) as session:
        campaign = await session.get(Campaign, campaign_id)
        brief = await ingest.ingest_brief_text(session, campaign=campaign, text=BRIEF)
    async with tenant_session(SecurityContext.system([lecturer["id"]])) as session:
        first = await ingest.embed_missing_chunks(session, [brief.id])
        again = await ingest.embed_missing_chunks(session, [brief.id])
        stored = (await session.execute(select(DocumentChunk).where(DocumentChunk.source_id == brief.id))).scalars().all()
    assert first == len(stored) > 0 and again == 0


async def test_the_worker_embeds_at_once_and_queues_nothing(factory, owner_db):
    """In the worker (enable_local_model), ingestion embeds directly: no extra job."""
    lecturer = await factory.user("lecturer")
    campaign_id = await factory.campaign(lecturer["id"], status="open")
    async with tenant_session(SecurityContext.system([lecturer["id"]])) as session:
        campaign = await session.get(Campaign, campaign_id)
        await ingest.ingest_brief_text(session, campaign=campaign, text=BRIEF)
    assert await owner_db.fetchval("SELECT count(*) FROM document_chunks WHERE embedding IS NULL") == 0
    assert await owner_db.fetchval("SELECT count(*) FROM jobs") == 0
