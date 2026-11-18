"""Canonical text and deterministic quotation matching.

Everything the platform stores for retrieval (rubric, brief, proposal) goes through
`normalize_text()` exactly once. Character offsets anywhere in the system (document
chunks, judge scores, coach hints) refer to that normalised string.

`locate_quote()` is the "decidedly unintelligent" step of the evidence gate (IR 3.7.4):
it checks that a quotation appears character for character in the source. To be fair to
the model without becoming fuzzy, it forgives exactly three things:
  * runs of whitespace (a quote may join two lines with one space),
  * typographic variants (curly quotes, en/em dashes, ellipsis characters) because the
    same normalisation is applied to the quote,
  * punctuation or quote marks at the two ends of the quotation.
Anything else - a changed word, a dropped word, an elision "...", a fixed typo - fails.
The stored quotation is always the exact source substring at the matched offsets, which is
what the database trigger re-verifies.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_ZERO_WIDTH = re.compile("[​‌‍‎‏⁠﻿­]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TRANSLATE = str.maketrans(
    {
        "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "´": "'",
        "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
        "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
        "…": "...",
        " ": " ", " ": " ", " ": " ", " ": " ", " ": " ", "　": " ",
        "\t": " ",
        "•": "-", "●": "-", "▪": "-", "‣": "-", "⁃": "-",
    }
)
_SPACES = re.compile(r"[ ]{2,}")
_TRAILING = re.compile(r"[ ]+\n")
_MANY_NEWLINES = re.compile(r"\n{3,}")
_WS = re.compile(r"\s+")
_WORD = re.compile(r"[A-Za-z0-9]+(?:['\-][A-Za-z0-9]+)*")
_TOKEN = re.compile(r"\w+|[^\w\s]")
_EDGE = " \n\"'`.,;:!?()[]{}<>-*_"


def normalize_text(raw: str) -> str:
    """Canonical form for stored documents. Keeps paragraph breaks (\\n\\n)."""
    text = unicodedata.normalize("NFKC", raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ZERO_WIDTH.sub("", text)
    text = _CONTROL.sub("", text)
    text = text.translate(_TRANSLATE)
    text = _SPACES.sub(" ", text)
    text = _TRAILING.sub("\n", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _MANY_NEWLINES.sub("\n\n", text)
    return text.strip()


def word_count(text: str) -> int:
    return len(_WORD.findall(text))


def approx_tokens(text: str) -> int:
    """Approximate model tokens: words and punctuation marks, scaled for sub-word splits."""
    return int(round(len(_TOKEN.findall(text)) * 1.15))


def words(text: str) -> list[str]:
    return _WORD.findall(text)


@dataclass(frozen=True)
class QuoteMatch:
    start: int
    end: int
    text: str  # == source[start:end]


@dataclass(frozen=True)
class QuoteCheck:
    ok: bool
    reason: str | None = None  # empty | elided | too_short | too_long | not_found | outside_span
    match: QuoteMatch | None = None

    @property
    def message(self) -> str:
        return {
            None: "verified",
            "empty": "the quotation was empty",
            "elided": "the quotation skipped words with an ellipsis; quote one continuous passage",
            "too_short": "the quotation was too short to be evidence",
            "too_long": "the quotation was too long; quote only the decisive passage",
            "not_found": "the quotation does not appear character for character in the source text",
            "outside_span": "the quotation comes from a different part of the document than required",
        }.get(self.reason, self.reason or "")


def _collapse_with_map(source: str) -> tuple[str, list[int]]:
    """Collapse whitespace runs to single spaces; return (collapsed, index_map) where
    index_map[i] is the position in `source` of collapsed[i]."""
    out: list[str] = []
    index: list[int] = []
    previous_space = False
    for i, ch in enumerate(source):
        if ch.isspace():
            if previous_space:
                continue
            out.append(" ")
            index.append(i)
            previous_space = True
        else:
            out.append(ch)
            index.append(i)
            previous_space = False
    return "".join(out), index


def clean_quote(quote: str) -> str:
    q = normalize_text(quote or "")
    q = _WS.sub(" ", q)
    return q.strip(_EDGE)


def locate_quote(
    source: str,
    quote: str,
    *,
    min_words: int = 1,
    max_chars: int = 2000,
    within: tuple[int, int] | None = None,
    prefer: list[tuple[int, int]] | None = None,
) -> QuoteCheck:
    """Find `quote` in `source` (an already-normalised document).

    within  -> the match must lie entirely inside [start, end) of the source
    prefer  -> spans (e.g. retrieved chunks) tried first when the quote occurs more than once
    """
    if not quote or not quote.strip():
        return QuoteCheck(False, "empty")
    if "..." in quote or "…" in quote or "[...]" in quote:
        return QuoteCheck(False, "elided")
    needle = clean_quote(quote)
    if not needle:
        return QuoteCheck(False, "empty")
    if len(words(needle)) < min_words:
        return QuoteCheck(False, "too_short")
    if len(needle) > max_chars:
        return QuoteCheck(False, "too_long")

    collapsed, index = _collapse_with_map(source)
    hits: list[QuoteMatch] = []
    start = collapsed.find(needle)
    while start != -1:
        end = start + len(needle)
        o_start = index[start]
        o_end = index[end - 1] + 1
        hits.append(QuoteMatch(o_start, o_end, source[o_start:o_end]))
        start = collapsed.find(needle, start + 1)
    if not hits:
        return QuoteCheck(False, "not_found")

    if within is not None:
        lo, hi = within
        hits = [h for h in hits if h.start >= lo and h.end <= hi]
        if not hits:
            return QuoteCheck(False, "outside_span")
    if prefer:
        for span_start, span_end in prefer:
            for hit in hits:
                if hit.start >= span_start and hit.end <= span_end:
                    return QuoteCheck(True, None, hit)
    return QuoteCheck(True, None, hits[0])


def token_set(text: str) -> set[str]:
    stop = _STOPWORDS
    return {w.lower() for w in words(text) if len(w) > 2 and w.lower() not in stop}


def overlap_ratio(a: str, b: str) -> float:
    """Share of `a`'s content words that also appear in `b` (0..1)."""
    ta, tb = token_set(a), token_set(b)
    if not ta:
        return 0.0
    return len(ta & tb) / len(ta)


_STOPWORDS = frozenset(
    """a about above after again against all also am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has have having he
    her here hers herself him himself his how i if in into is it its itself just me more most my myself no nor not
    now of off on once only or other our ours ourselves out over own same she should so some such than that the
    their theirs them themselves then there these they this those through to too under until up very was we were
    what when where which while who whom why will with would you your yours yourself yourselves per via within
    without must shall may might each every""".split()
)
