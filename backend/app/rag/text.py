"""Canonical text and deterministic quotation matching.

Everything the platform stores for retrieval (rubric, brief, proposal) goes through
`normalize_text()` exactly once. Character offsets anywhere in the system (document
chunks, judge scores, coach hints) refer to that normalised string.

Normalisation (SPEC 4.6, NFR7)
------------------------------
1. Invisible characters are removed: every Unicode FORMAT character (category Cf: zero-
   width spaces and joiners, soft hyphens, the byte-order mark, the bidirectional controls
   U+202A-U+202E and U+2066-U+2069 used for "Trojan Source" tricks), the TAG block
   U+E0000-U+E007F (it can spell out ASCII that a reader never sees but a language model
   reads) and the variation selectors U+FE00-U+FE0F / U+E0100-U+E01EF. `count_invisible()`
   reports how many were removed, for the submission's sanitisation report.
2. An explicit compatibility map: ligatures (ﬁ -> fi), fullwidth ASCII (Ａ -> A), every
   kind of space (no-break, thin, ideographic ...) -> " ", curly quotes -> straight quotes,
   dashes -> "-", "…" -> "...", bullets -> "-".
3. Unicode NFC (canonical composition only).

Why NFC + a map and not NFKC: NFKC also rewrites CONTENT - 10⁶ becomes 106, m² becomes
m2 and ½ becomes 1⁄2 - so a quotation of the stored text would no longer show what the
student wrote. Rows stored before this change were normalised with NFKC; that is safe,
because nothing re-normalises stored text before using offsets into it (quotations are
normalised, the source is not), and `locate_quote()` ignores invisible characters that an
older stored text may still contain.

Quotation matching
------------------
`locate_quote()` is the "decidedly unintelligent" step of the evidence gate (IR 3.7.4):
it checks that a quotation appears character for character in the source. To be fair to
the model without becoming fuzzy, it forgives exactly four things:
  * runs of whitespace (a quote may join two lines with one space),
  * typographic variants (curly quotes, en/em dashes, ellipsis characters, fullwidth
    letters) because the same normalisation is applied to the quote,
  * invisible format characters in the source (see 1 above),
  * punctuation or quote marks at the two ends of the quotation.
Anything else - a changed word, a dropped word, an elision "...", a fixed typo - fails.
A quotation containing "..." is first matched LITERALLY (the source may really contain
"..." - every "…" is stored as "..."), and only reported as an elision when that fails.
The stored quotation is always the exact source substring at the matched offsets, which is
what the database trigger re-verifies.

Words and tokens are Unicode-aware: a word is a run of letters or digits of ANY script
(with their combining marks, so Devanagari or Arabic words stay whole), and every CJK
ideograph or kana character counts as one word, because Chinese and Japanese are written
without spaces.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from array import array
from dataclasses import dataclass
from functools import lru_cache

# --------------------------------------------------------------------------- invisible characters
# Ranges named explicitly in the comments above; everything else in category Cf is found by
# scanning the Unicode database once (lazily, ~0.15 s on first use).
_BIDI_CONTROLS = frozenset([*range(0x202A, 0x202F), *range(0x2066, 0x206A)])
_TAG_BLOCK = (0xE0000, 0xE007F)
_VARIATION_SELECTORS = ((0xFE00, 0xFE0F), (0xE0100, 0xE01EF))


def _ranges(code_points: list[int]) -> list[tuple[int, int]]:
    """[1, 2, 3, 7] -> [(1, 3), (7, 7)]: compact ranges for a regex character class."""
    out: list[tuple[int, int]] = []
    for cp in code_points:
        if out and cp == out[-1][1] + 1:
            out[-1] = (out[-1][0], cp)
        else:
            out.append((cp, cp))
    return out


def _char_class(ranges: list[tuple[int, int]]) -> str:
    parts = [re.escape(chr(a)) if a == b else f"{re.escape(chr(a))}-{re.escape(chr(b))}" for a, b in ranges]
    return "[" + "".join(parts) + "]"


@lru_cache(maxsize=1)
def _invisible_code_points() -> frozenset[int]:
    """Every character normalize_text removes as invisible: Cf, the tag block, variation selectors."""
    code_points = {cp for cp in range(sys.maxunicode + 1) if unicodedata.category(chr(cp)) == "Cf"}
    code_points.update(range(_TAG_BLOCK[0], _TAG_BLOCK[1] + 1))
    for low, high in _VARIATION_SELECTORS:
        code_points.update(range(low, high + 1))
    return frozenset(code_points)


@lru_cache(maxsize=1)
def _invisible_re() -> re.Pattern[str]:
    return re.compile(_char_class(_ranges(sorted(_invisible_code_points()))))


def is_invisible(ch: str) -> bool:
    """True for a character normalize_text() removes as invisible."""
    return ord(ch) in _invisible_code_points()


@lru_cache(maxsize=1)
def _mark_class() -> str:
    """Combining marks (Mn, Mc, Me): vowel signs and diacritics that belong to the letter before."""
    marks = [cp for cp in range(sys.maxunicode + 1) if unicodedata.category(chr(cp)) in ("Mn", "Mc", "Me")]
    return _char_class(_ranges(marks))


def _invisible_kind(ch: str) -> str:
    cp = ord(ch)
    if cp in _BIDI_CONTROLS:
        return "bidi_controls"
    if _TAG_BLOCK[0] <= cp <= _TAG_BLOCK[1]:
        return "tag_characters"
    if any(low <= cp <= high for low, high in _VARIATION_SELECTORS):
        return "variation_selectors"
    return "format_characters"  # zero-width spaces/joiners, soft hyphens, BOM, other Cf


def count_invisible(text: str) -> dict[str, int]:
    """How many invisible characters normalize_text() will remove from `text`, by kind
    (format_characters, bidi_controls, tag_characters, variation_selectors). Only kinds
    that occur are listed. Recorded in submissions.sanitisation (NFR7)."""
    counts: dict[str, int] = {}
    for match in _invisible_re().finditer(text or ""):
        kind = _invisible_kind(match.group(0))
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def hidden_tag_text(text: str) -> str:
    """ASCII spelled with TAG characters (U+E0020-U+E007E map to ' '-'~'): invisible to a
    reader but readable by a language model ("ASCII smuggling"). Returned so extraction can
    show the lecturer what was hidden."""
    return "".join(chr(ord(ch) - 0xE0000) for ch in text or "" if 0xE0020 <= ord(ch) <= 0xE007E)


# --------------------------------------------------------------------------- the explicit map
_TRANSLATE: dict[int, str] = {
    # typographic quotes and primes
    0x2018: "'", 0x2019: "'", 0x201A: "'", 0x201B: "'", 0x2032: "'", 0x00B4: "'",
    0x201C: '"', 0x201D: '"', 0x201E: '"', 0x201F: '"', 0x2033: '"',
    # dashes and the minus sign
    0x2010: "-", 0x2011: "-", 0x2012: "-", 0x2013: "-", 0x2014: "-", 0x2015: "-", 0x2212: "-",
    # the ellipsis character: stored as three full stops
    0x2026: "...",
    # bullets
    0x2022: "-", 0x25CF: "-", 0x25AA: "-", 0x2023: "-", 0x2043: "-",
    # ligatures (PDF fonts often emit these for "fi", "fl", "ff" ...)
    0xFB00: "ff", 0xFB01: "fi", 0xFB02: "fl", 0xFB03: "ffi", 0xFB04: "ffl", 0xFB05: "st", 0xFB06: "st",
    # line and paragraph separators
    0x0085: "\n", 0x2028: "\n", 0x2029: "\n\n",
    # tab
    0x0009: " ",
}
# Every kind of visible space (no-break, en/em, thin, hair, narrow, ideographic ...).
for _cp in (0x00A0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000):
    _TRANSLATE[_cp] = " "
# Fullwidth ASCII (U+FF01-U+FF5E) -> ASCII, e.g. "ＲＭ１０" -> "RM10".
for _cp in range(0xFF01, 0xFF5F):
    _TRANSLATE[_cp] = chr(_cp - 0xFEE0)
del _cp

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACES = re.compile(r"[ ]{2,}")
_TRAILING = re.compile(r"[ ]+\n")
_MANY_NEWLINES = re.compile(r"\n{3,}")
_WS = re.compile(r"\s+")
_EDGE = " \n\"'`.,;:!?()[]{}<>-*_"
ELLIPSIS = "..."


def normalize_text(raw: str) -> str:
    """Canonical form for stored documents (see the module docstring). Keeps paragraph
    breaks (\\n\\n). Idempotent: normalising the result again changes nothing."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = _invisible_re().sub("", text)
    text = _CONTROL.sub("", text)
    # The map runs BEFORE NFC: a mapped letter followed by a combining mark ("Ａ" + U+0301)
    # must still be composed, or a second pass would change the text again.
    text = text.translate(_TRANSLATE)
    text = unicodedata.normalize("NFC", text)
    text = _SPACES.sub(" ", text)
    text = _TRAILING.sub("\n", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _MANY_NEWLINES.sub("\n\n", text)
    return text.strip()


# --------------------------------------------------------------------------- words and tokens
# CJK ideographs and kana: one word (and one token) per character.
_CJK = (
    "[々-〇ぁ-ゖゝ-ゟァ-ヺー-ヿㇰ-ㇿ㐀-䶿"
    "一-鿿豈-﫿ｦ-ﾟ\U0001b000-\U0001b16f\U00020000-\U0003134f]"
)


@lru_cache(maxsize=1)
def word_re() -> re.Pattern[str]:
    """A word: letters/digits of any script with their combining marks, optionally joined by
    an apostrophe or hyphen ("It's", "cash-flow", "12-month"); or one CJK character."""
    piece = rf"(?:(?!{_CJK})[^\W_]{_mark_class()}*)+"
    return re.compile(rf"{_CJK}|{piece}(?:['\-]{piece})*")


# Model-token estimate: a CJK character, a run of other word characters, or one symbol.
TOKEN_RE = re.compile(rf"{_CJK}|(?:(?!{_CJK})\w)+|[^\w\s]")
TOKEN_SCALE = 1.15  # sub-word splits: real tokenizers cut long or rare words into pieces


def word_count(text: str) -> int:
    return len(word_re().findall(text or ""))


def approx_tokens(text: str) -> int:
    """Approximate model tokens: words and punctuation marks, scaled for sub-word splits."""
    return int(round(len(TOKEN_RE.findall(text or "")) * TOKEN_SCALE))


def words(text: str) -> list[str]:
    return word_re().findall(text or "")


# --------------------------------------------------------------------------- quotations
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


@lru_cache(maxsize=8)
def _collapse_with_map(source: str) -> tuple[str, array[int]]:
    """Collapse whitespace runs to single spaces and drop invisible format characters;
    return (collapsed, index_map) where index_map[i] is the position in `source` of
    collapsed[i]. Cached (as a compact array, 8 bytes per character): the gate and the
    Coach filter check several quotes against the same source."""
    invisible = _invisible_code_points()
    out: list[str] = []
    index: array[int] = array("q")
    previous_space = False
    for i, ch in enumerate(source):
        if ord(ch) in invisible:
            continue  # an older stored text may still contain one; a quotation never does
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
    """A quotation in the canonical form of the stored text: same normalisation, one space
    for every whitespace run, and the punctuation at its two ends removed."""
    q = normalize_text(quote or "")
    q = _WS.sub(" ", q)
    return q.strip(_EDGE)


def _occurrences(source: str, needle: str) -> list[QuoteMatch]:
    collapsed, index = _collapse_with_map(source)
    hits: list[QuoteMatch] = []
    start = collapsed.find(needle)
    while start != -1:
        end = start + len(needle)
        o_start, o_end = index[start], index[end - 1] + 1
        hits.append(QuoteMatch(o_start, o_end, source[o_start:o_end]))
        start = collapsed.find(needle, start + 1)
    return hits


def find_quote_occurrences(source: str, quote: str) -> list[QuoteMatch]:
    """Every place `quote` occurs in `source`, matched exactly as locate_quote() matches
    (normalised quote, whitespace runs and invisible characters forgiven), in order."""
    needle = clean_quote(quote)
    return _occurrences(source, needle) if needle else []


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
    needle = clean_quote(quote)
    if not needle:
        return QuoteCheck(False, "empty")
    too_short = len(words(needle)) < min_words
    too_long = len(needle) > max_chars
    # Literal match first: "..." may be real source text ("…" is stored as "...").
    hits = [] if too_long else _occurrences(source, needle)
    if not hits:
        if ELLIPSIS in needle:
            return QuoteCheck(False, "elided")
        if too_short:
            return QuoteCheck(False, "too_short")
        return QuoteCheck(False, "too_long" if too_long else "not_found")
    if too_short:
        return QuoteCheck(False, "too_short")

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
