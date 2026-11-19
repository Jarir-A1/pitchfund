"""Ingestion + hybrid retrieval against the real database (SPEC 4.6), in a system context."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

import app.main  # noqa: F401 - applies the TeamMember.user mapper fix in services/auth.py
from app.db.models import Brief, Campaign, DocumentChunk, Rubric, RubricCriterion, Submission
from app.db.session import SecurityContext, tenant_session
from app.rag import ingest
from app.rag.retrieval import lexical_query, retrieve

FIXTURES = Path(__file__).parent / "fixtures" / "rag"
BRIEF = "# Assignment brief\n\nWrite a venture proposal.\n\n## Deliverables\n\nA proposal of 1,500 words and a five-minute pitch video.\n\n## Deadline\n\nSubmit by week 12."


async def seed_corpus(factory: Any) -> dict[str, Any]:
    lecturer = await factory.user("lecturer")
    campaign_id = await factory.campaign(lecturer["id"], status="open")
    team_id = await factory.team(campaign_id, lecturer["id"])
    ctx = SecurityContext.system([lecturer["id"]])
    async with tenant_session(ctx) as session:
        campaign = await session.get(Campaign, campaign_id)
        rubric = await ingest.ingest_rubric_text(session, campaign=campaign, text=(FIXTURES / "rubric.md").read_text("utf-8"))
        await ingest.confirm_rubric(session, rubric)
        brief = await ingest.ingest_brief_text(session, campaign=campaign, text=BRIEF)
        submission = Submission(
            team_id=team_id, campaign_id=campaign_id, owner_lecturer_id=lecturer["id"], version_no=1,
            proposal_status="processing", proposal_filename="p.md",
        )
        session.add(submission)
        await session.flush()
        data = (FIXTURES / "proposal_campuscrate.md").read_bytes()
        await ingest.ingest_proposal(session, submission, data, "proposal.md", None)
        return {"ctx": ctx, "campaign_id": campaign_id, "rubric_id": rubric.id, "brief_id": brief.id, "submission_id": submission.id}


async def test_every_stored_chunk_is_an_exact_slice_of_its_source(factory):
    seeded = await seed_corpus(factory)
    async with tenant_session(seeded["ctx"]) as session:
        rubric = await session.get(Rubric, seeded["rubric_id"])
        brief = await session.get(Brief, seeded["brief_id"])
        submission = await session.get(Submission, seeded["submission_id"])
        sources = {rubric.id: rubric.canonical_text, brief.id: brief.source_text, submission.id: submission.proposal_text}
        chunks = (await session.execute(select(DocumentChunk))).scalars().all()
        criteria = (await session.execute(select(RubricCriterion))).scalars().all()
    assert submission.proposal_status == "ready" and submission.proposal_word_count > 1000
    assert {c.source_type for c in chunks} == {"rubric", "brief", "proposal"}
    for chunk in chunks:
        assert chunk.content_text == sources[chunk.source_id][chunk.char_start : chunk.char_end]
        assert len(chunk.embedding) == 384 and chunk.embedding_model
    assert sum(1 for c in chunks if c.source_type == "rubric") == 4  # one chunk per criterion
    for criterion in criteria:  # descriptor spans locate the descriptor in the canonical text
        assert rubric.canonical_text[criterion.char_start : criterion.char_end] == criterion.descriptor_text


@pytest.mark.parametrize("mode", ["vector", "lexical", "hybrid"])
async def test_rubric_query_finds_the_matching_criterion(factory, mode):
    seeded = await seed_corpus(factory)
    async with tenant_session(seeded["ctx"]) as session:
        hits = await retrieve(
            session, campaign_id=seeded["campaign_id"], source_type="rubric",
            query="break-even point and cash flow forecast for three years", mode=mode, top_k=2,
        )
        c2 = await session.scalar(select(RubricCriterion.id).where(RubricCriterion.code == "C2"))
    assert hits and hits[0].criterion_id == c2
    if mode == "hybrid":
        assert hits[0].vector_rank is not None and hits[0].lexical_rank is not None


async def test_proposal_retrieval_is_filtered_by_source_and_tenant(factory):
    seeded = await seed_corpus(factory)
    query = "main risks, their likelihood and impact, and mitigation actions"
    async with tenant_session(seeded["ctx"]) as session:
        hits = await retrieve(
            session, campaign_id=seeded["campaign_id"], source_type="proposal", query=query,
            source_ids=[seeded["submission_id"]], top_k=3,
        )
        other_source = await retrieve(
            session, campaign_id=seeded["campaign_id"], source_type="proposal", query=query, source_ids=[uuid.uuid4()]
        )
        no_source = await retrieve(session, campaign_id=seeded["campaign_id"], source_type="proposal", query=query, source_ids=[])
    assert any("food safety" in hit.text for hit in hits)
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
    assert other_source == [] and no_source == []
    # Row-level security: another lecturer's context cannot retrieve anything (NFR1).
    async with tenant_session(SecurityContext.system([uuid.uuid4()])) as session:
        assert await retrieve(session, campaign_id=seeded["campaign_id"], source_type="proposal", query=query) == []


def test_lexical_query_is_an_or_query_without_operators():
    assert lexical_query("Market size OR risks, and NOT costs!") == "market or size or risks or costs"
    assert lexical_query("!!!") == ""
