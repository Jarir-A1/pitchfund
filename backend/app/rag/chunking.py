"""Type-aware chunking of the retrieval corpus (IR 3.7.2, SPEC 4.6).

"Chunking decides what a citation can point at, which makes it the most consequential
parameter in the pipeline" (IR 3.7.2). The three corpus sources differ, so they are cut
differently:

    rubric    one chunk per criterion, no overlap. A criterion is a self-contained unit;
              splitting one would let the Judge quote half a descriptor.
    brief     one chunk per heading section, each prefixed by ~40 tokens of the text
              before it, so a requirement that spans a section boundary is retrievable
              from either side. Sections longer than the embedding model can read are
              split further (same heading).
    proposal  sliding windows (settings.proposal_chunk_tokens / proposal_chunk_overlap)
              that start and end on sentence boundaries whenever possible. Student
              proposals have unreliable headings, so semantic splitting is unreliable.

THE invariant, relied on by the evidence gate and tested on random inputs:

    chunk.text == source[chunk.char_start:chunk.char_end]

so a chunk can always be traced back to exact offsets in the stored (normalised) text.

Token counts use the same estimate as rag.text.approx_tokens (words and punctuation
marks, scaled by 1.15 for sub-word splits). The retrieval benchmark measures how this
estimate compares with the embedding model's real tokenizer. The estimate is CJK-aware:
Chinese and Japanese have no spaces, so a "word" run would make a whole paragraph one
token and a chunk far longer than the embedding model can read; instead every ideograph
or kana character counts as one token (rag.text.TOKEN_RE).
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.config import settings
from app.rag.text import TOKEN_RE, TOKEN_SCALE, approx_tokens

MAX_HEADING_CHARS = 300               # document_chunks.heading is VARCHAR(300)
DEFAULT_MAX_SECTION_TOKENS = 450      # below the 512-token limit of the BGE encoders


@dataclass(frozen=True)
class Chunk:
    """One retrievable unit. `key` carries the caller's identifier (e.g. the criterion
    a rubric chunk belongs to); it is not stored."""

    index: int
    text: str
    char_start: int
    char_end: int
    token_count: int
    heading: str | None = None
    key: str | None = None


@dataclass(frozen=True)
class Heading:
    """A heading line detected in a brief or proposal."""

    start: int
    end: int
    title: str
    level: int


# =============================================================================
# Token arithmetic
# =============================================================================
class _Tokens:
    """Token start offsets of one text, for O(log n) counting and walking back."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.starts = [m.start() for m in TOKEN_RE.finditer(text)]

    def count(self, start: int, end: int) -> int:
        """Tokens that START inside [start, end)."""
        return bisect_left(self.starts, end) - bisect_left(self.starts, start)

    def back(self, pos: int, n: int, floor: int) -> int:
        """Start offset of the token `n` tokens before `pos` (never before `floor`),
        moved forward to a word so an overlap never begins on a stray comma."""
        first = bisect_left(self.starts, floor)
        index = max(bisect_left(self.starts, pos) - n, first)
        limit = bisect_left(self.starts, pos)
        while index < limit and not self.text[self.starts[index]].isalnum():
            index += 1
        return self.starts[index] if index < limit else pos


def _raw(tokens: int) -> int:
    """approx-token budget -> raw-token budget."""
    return max(0, round(tokens / TOKEN_SCALE))


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


# =============================================================================
# Sentences and headings
# =============================================================================
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*(?=\s)")
_ABBREVIATIONS = frozenset(
    """e.g i.e mr mrs ms dr prof st no nos vs approx fig figs inc ltd co corp sdn bhd dept est jan feb mar apr
    jun jul aug sep sept oct nov dec mon tue wed thu fri sat sun al cf p pp vol ed eds rm a.m p.m""".split()
)
_ABBREV_WORD = re.compile(r"([A-Za-z][A-Za-z.]*)$")
_SENTENCE_START = re.compile(r"[A-Z0-9\"'(\[#*\-]")


def sentence_spans(text: str, start: int = 0, end: int | None = None) -> list[tuple[int, int]]:
    """Sentence-like units of text[start:end]: every line is split at sentence ends
    (a terminator followed by whitespace and a capital, digit, quote or bullet).
    Abbreviations ("e.g.", "Sdn. Bhd.") and initials ("J. Tan") do not end a sentence.
    Units never include surrounding whitespace."""
    end = len(text) if end is None else end
    spans: list[tuple[int, int]] = []
    line_start = start
    while line_start < end:
        newline = text.find("\n", line_start, end)
        line_end = end if newline == -1 else newline
        spans.extend(_split_line(text, *_trim(text, line_start, line_end)))
        line_start = line_end + 1
    return spans


def _split_line(text: str, start: int, end: int) -> list[tuple[int, int]]:
    if start >= end:
        return []
    out: list[tuple[int, int]] = []
    cursor = start
    for match in _SENTENCE_END.finditer(text, start, end):
        if _is_abbreviation(text, cursor, match.start()):
            continue
        following = match.end()
        while following < end and text[following].isspace():
            following += 1
        if following >= end or not _SENTENCE_START.match(text, following):
            continue
        out.append((cursor, match.end()))
        cursor = following
    out.append((cursor, end))
    return out


def _is_abbreviation(text: str, sentence_start: int, dot: int) -> bool:
    if text[dot] != ".":
        return False
    word = _ABBREV_WORD.search(text, sentence_start, dot)
    if word is None:
        return False
    token = word.group(1).lower().rstrip(".")
    return token in _ABBREVIATIONS or (len(token) == 1 and token.isalpha())


_MD_HEADING = re.compile(r"#{1,6}\s+(\S.*)")
_NUMBERED = re.compile(r"((?:\d{1,2}\.)*\d{1,2})[.)]?\s+([A-Z][^\n]*)")
_LABELLED = re.compile(
    r"(?:section|part|task|appendix|chapter|unit|stage|phase|step|module)\s+[0-9A-Z]{1,3}\b[^\n]*", re.IGNORECASE
)


def find_headings(text: str) -> list[Heading]:
    """Heading lines: '# Markdown' (DOCX headings arrive in this form), numbered
    '1.' / '2.1' titles, 'Section 2 ...' labels, short ALL-CAPS lines and short lines
    ending with ':'. Consecutive numbered lines are a list, not headings."""
    lines = _lines(text)
    headings: list[Heading] = []
    for i, (start, end) in enumerate(lines):
        line = text[start:end]
        heading = _heading_of(line, start, end, lines, i, text)
        if heading is not None:
            headings.append(heading)
    return headings


def _lines(text: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    position = 0
    for raw in text.split("\n"):
        start, end = _trim(text, position, position + len(raw))
        if start < end:
            out.append((start, end))
        position += len(raw) + 1
    return out


def _heading_of(line: str, start: int, end: int, lines: list[tuple[int, int]], i: int, text: str) -> Heading | None:
    words = line.split()
    if " | " in line or len(line) > 120:
        return None
    md = _MD_HEADING.fullmatch(line)
    if md:
        return Heading(start, end, _clean_title(md.group(1)), len(line) - len(line.lstrip("#")))
    short = len(words) <= 10 and not line.endswith((".", ";", ","))
    numbered = _NUMBERED.fullmatch(line)
    if numbered and short and not _in_numbered_list(lines, i, text):
        return Heading(start, end, _clean_title(line), numbered.group(1).count(".") + 1)
    if _LABELLED.fullmatch(line) and short:
        return Heading(start, end, _clean_title(line), 1)
    letters = [c for c in line if c.isalpha()]
    if short and len(letters) >= 3 and sum(c.isupper() for c in letters) >= 0.8 * len(letters):
        return Heading(start, end, _clean_title(line), 1)
    if line.endswith(":") and len(words) <= 8:
        return Heading(start, end, _clean_title(line), 2)
    return None


def _in_numbered_list(lines: list[tuple[int, int]], i: int, text: str) -> bool:
    for j in (i - 1, i + 1):
        if 0 <= j < len(lines):
            neighbour = text[lines[j][0] : lines[j][1]]
            if _NUMBERED.fullmatch(neighbour) or re.match(r"\d{1,2}[.)]\s", neighbour):
                return True
    return False


def _clean_title(title: str) -> str:
    cleaned = " ".join(title.strip().lstrip("#").split()).rstrip(":").strip()
    return cleaned[:MAX_HEADING_CHARS]


def _heading_for(headings: Sequence[Heading], start: int, end: int) -> str | None:
    """The heading in force at `start`, else the first heading inside the chunk."""
    current = None
    for heading in headings:
        if heading.start <= start:
            current = heading.title
        elif heading.start < end and current is None:
            return heading.title
        else:
            break
    return current


# =============================================================================
# Sliding windows (used for proposals and for over-long brief sections)
# =============================================================================
def _units(text: str, start: int, end: int, max_unit: int, tokens: _Tokens) -> list[tuple[int, int]]:
    """Sentences of text[start:end]; a sentence longer than `max_unit` raw tokens is cut
    into consecutive token runs so that every unit fits into a window."""
    units: list[tuple[int, int]] = []
    for s_start, s_end in sentence_spans(text, start, end):
        if tokens.count(s_start, s_end) <= max_unit:
            units.append((s_start, s_end))
            continue
        token_slice = [m for m in TOKEN_RE.finditer(text, s_start, s_end)]
        for i in range(0, len(token_slice), max_unit):
            piece = token_slice[i : i + max_unit]
            units.append((piece[0].start(), piece[-1].end()))
    return units


def _windows(text: str, start: int, end: int, window: int, overlap: int, tokens: _Tokens) -> list[tuple[int, int]]:
    """Greedy sentence-aligned windows of at most `window` raw tokens over text[start:end].

    Each window after the first starts with the trailing sentences of the previous one
    that fit into `overlap` tokens. When the last sentence alone is longer than the
    overlap, the overlap starts inside it (on a word) - the only case in which a window
    does not begin on a sentence boundary."""
    units = _units(text, start, end, max(1, window - overlap), tokens)
    if not units:
        return []
    spans: list[tuple[int, int]] = []
    i, cursor = 0, units[0][0]
    while True:
        total = tokens.count(cursor, units[i][1])
        j = i
        while j + 1 < len(units) and total + tokens.count(*units[j + 1]) <= window:
            j += 1
            total += tokens.count(*units[j])
        spans.append((cursor, units[j][1]))
        if j == len(units) - 1:
            return spans
        i, cursor = _next_window_start(units, i, j, overlap, tokens)


def _next_window_start(
    units: list[tuple[int, int]], i: int, j: int, overlap: int, tokens: _Tokens
) -> tuple[int, int]:
    k, carried = j, 0
    while k > i and carried + tokens.count(*units[k]) <= overlap:
        carried += tokens.count(*units[k])
        k -= 1
    if k < j:  # whole trailing sentences fit: sentence-aligned overlap
        return k + 1, units[k + 1][0]
    if overlap > 0:  # the last sentence is longer than the overlap: start inside it
        back = tokens.back(units[j][1], overlap, floor=units[j][0])
        if back < units[j][1]:
            return j + 1, back
    return j + 1, units[j + 1][0]


# =============================================================================
# Public chunkers
# =============================================================================
def chunk_rubric(canonical_text: str, blocks: Iterable[tuple[str, int, int]]) -> list[Chunk]:
    """One chunk per criterion over the canonical rubric text (no overlap).

    blocks = [(criterion_key, block_start, block_end)] in document order. The chunk
    text is the whole block (header line + descriptor), trimmed of outer whitespace;
    its heading is the block's first line and `key` is the criterion key."""
    chunks: list[Chunk] = []
    previous_end = 0
    for index, (key, block_start, block_end) in enumerate(blocks):
        if not 0 <= block_start < block_end <= len(canonical_text):
            raise ValueError(f"criterion block {key!r} [{block_start}, {block_end}) is outside the rubric text")
        if block_start < previous_end:
            raise ValueError(f"criterion block {key!r} overlaps the previous block or is out of order")
        start, end = _trim(canonical_text, block_start, block_end)
        if start >= end:
            raise ValueError(f"criterion block {key!r} is empty")
        text = canonical_text[start:end]
        heading = _clean_title(text.split("\n", 1)[0])
        chunks.append(Chunk(index, text, start, end, approx_tokens(text), heading or None, str(key)))
        previous_end = block_end
    return chunks


def chunk_brief(
    text: str, overlap_tokens: int | None = None, *, max_section_tokens: int = DEFAULT_MAX_SECTION_TOKENS
) -> list[Chunk]:
    """One chunk per heading section of the assignment brief.

    Every chunk after the first is prefixed by about `overlap_tokens`
    (settings.brief_overlap_tokens, ~40) tokens of the text before it: its char_start
    moves back accordingly, so the invariant still holds. A section with no body (a
    heading directly followed by another heading) is merged into the next section."""
    overlap = settings.brief_overlap_tokens if overlap_tokens is None else overlap_tokens
    if overlap < 0:
        raise ValueError("overlap_tokens must not be negative")
    if not text.strip():
        return []
    tokens = _Tokens(text)
    pieces: list[tuple[int, int, str | None, bool]] = []  # (start, end, heading, starts_section)
    for s_start, s_end, heading in _sections(text, find_headings(text)):
        if tokens.count(s_start, s_end) <= _raw(max_section_tokens):
            pieces.append((s_start, s_end, heading, True))
            continue
        windows = _windows(text, s_start, s_end, _raw(max_section_tokens), _raw(overlap), tokens)
        pieces += [(w_start, w_end, heading, n == 0) for n, (w_start, w_end) in enumerate(windows)]

    chunks: list[Chunk] = []
    for index, (start, end, heading, starts_section) in enumerate(pieces):
        if index > 0 and starts_section and overlap > 0:
            start = tokens.back(start, _raw(overlap), floor=pieces[index - 1][0])
        body = text[start:end]
        chunks.append(Chunk(index, body, start, end, approx_tokens(body), heading))
    return chunks


def _sections(text: str, headings: list[Heading]) -> list[tuple[int, int, str | None]]:
    """[(start, end, heading)] covering the text from heading to heading."""
    bounds = [h.start for h in headings]
    titles: list[str | None] = [h.title for h in headings]
    if not bounds or _trim(text, 0, bounds[0])[0] < _trim(text, 0, bounds[0])[1]:
        bounds.insert(0, 0)
        titles.insert(0, None)
    sections: list[tuple[int, int, str | None]] = []
    pending: tuple[int, str | None] | None = None  # a heading-only section waiting to merge
    for n, start in enumerate(bounds):
        end = bounds[n + 1] if n + 1 < len(bounds) else len(text)
        s, e = _trim(text, start, end)
        if s >= e:
            continue
        heading_only = titles[n] is not None and "\n" not in text[s:e].strip()
        if heading_only and n + 1 < len(bounds):
            pending = pending or (s, titles[n])
            continue
        if pending is not None:
            s, pending = pending[0], None
        sections.append((s, e, titles[n]))
    return sections


def chunk_proposal(
    text: str, window_tokens: int | None = None, overlap_tokens: int | None = None
) -> list[Chunk]:
    """Sentence-aligned sliding windows over a proposal (IR 3.7.2).

    window_tokens / overlap_tokens default to settings.proposal_chunk_tokens /
    settings.proposal_chunk_overlap (the values chosen by the retrieval benchmark)."""
    window = settings.proposal_chunk_tokens if window_tokens is None else window_tokens
    overlap = settings.proposal_chunk_overlap if overlap_tokens is None else overlap_tokens
    if window <= 0 or overlap < 0 or overlap >= window:
        raise ValueError("window_tokens must be positive and larger than overlap_tokens (which must be >= 0)")
    if not text.strip():
        return []
    tokens = _Tokens(text)
    headings = find_headings(text)
    spans = _windows(text, 0, len(text), max(1, _raw(window)), _raw(overlap), tokens)
    return [
        Chunk(i, text[s:e], s, e, approx_tokens(text[s:e]), _heading_for(headings, s, e))
        for i, (s, e) in enumerate(spans)
    ]


__all__ = [
    "Chunk",
    "Heading",
    "TOKEN_RE",
    "chunk_brief",
    "chunk_proposal",
    "chunk_rubric",
    "find_headings",
    "sentence_spans",
]
