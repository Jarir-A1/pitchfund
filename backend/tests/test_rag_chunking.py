"""Chunking invariants (SPEC 4.6): every chunk is an exact slice of its source text."""

from __future__ import annotations

import random

import pytest

from app.rag.chunking import chunk_brief, chunk_proposal, chunk_rubric
from app.rag.text import normalize_text

WORDS = "market revenue team risk customer forecast supplier student growth cost price launch plan".split()


def random_document(seed: int, paragraphs: int = 12) -> str:
    rng = random.Random(seed)
    parts = []
    for p in range(paragraphs):
        if p % 4 == 0:
            parts.append(f"## Section {p // 4 + 1}")
        sentences = [
            " ".join(rng.choice(WORDS) for _ in range(rng.randint(5, 18))).capitalize() + rng.choice([".", "!", "?"])
            for _ in range(rng.randint(2, 6))
        ]
        parts.append(" ".join(sentences))
    return normalize_text("\n\n".join(parts))


@pytest.mark.parametrize("seed", range(8))
def test_proposal_chunks_are_exact_slices_that_cover_the_text(seed):
    text = random_document(seed)
    chunks = chunk_proposal(text, 120, 20)
    assert chunks and [c.index for c in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert chunk.text == text[chunk.char_start : chunk.char_end]
        assert chunk.token_count > 0
    assert chunks[0].char_start == 0 and chunks[-1].char_end == len(text)
    for previous, chunk in zip(chunks, chunks[1:], strict=False):
        assert chunk.char_start <= previous.char_end  # windows overlap or touch: no gaps
        assert chunk.char_start > previous.char_start  # and always move forward


@pytest.mark.parametrize("seed", range(4))
def test_brief_chunks_are_exact_slices_with_headings(seed):
    text = random_document(seed)
    chunks = chunk_brief(text, overlap_tokens=10)
    assert chunks
    for chunk in chunks:
        assert chunk.text == text[chunk.char_start : chunk.char_end]
    assert any(chunk.heading and chunk.heading.startswith("Section") for chunk in chunks)


def test_rubric_gives_one_chunk_per_criterion_block():
    text = "C1 - A (max 5 points, weight 50%)\nFirst descriptor.\n\nC2 - B (max 5 points, weight 50%)\nSecond one.\n\n"
    second = text.index("C2")
    chunks = chunk_rubric(text, [("C1", 0, second), ("C2", second, len(text))])
    assert [c.key for c in chunks] == ["C1", "C2"]
    for chunk in chunks:
        assert chunk.text == text[chunk.char_start : chunk.char_end]
    assert chunks[0].char_end <= chunks[1].char_start  # no overlap between criteria


@pytest.mark.parametrize(("window", "overlap"), [(0, 0), (50, 50), (50, -1)])
def test_invalid_window_settings_are_rejected(window, overlap):
    with pytest.raises(ValueError):
        chunk_proposal("Some text here.", window, overlap)


def test_empty_text_has_no_chunks():
    assert chunk_proposal("   ") == [] and chunk_brief("") == []


def test_cjk_text_is_cut_into_bounded_chunks():
    """Without spaces, a CJK paragraph used to count as ONE token and became one huge chunk."""
    text = normalize_text(("\u6211\u4eec\u7684\u5e02\u573a\u662f\u5927\u5b66\u751f" * 40 + "\u3002") * 6)
    chunks = chunk_proposal(text, 350, 60)
    assert len(chunks) > 3
    assert all(chunk.token_count <= 420 for chunk in chunks)
    assert all(text[c.char_start : c.char_end] == c.text for c in chunks)
