"""Built-in offline Coach and Judge: transparent, deterministic heuristics.

Used whenever no language-model key is configured (AI_PRESET=offline, or a missing key;
see app/ai/base.py). The platform must still work end to end before any API key is added, in CI
and on a laptop without internet (NFR14), so these functions produce the SAME output
shapes as the models - CoachReviewOutput, CoachAskOutput, JudgeOutput - and every output
passes the same guardrails as a model's would (coach_filter, judge_gate). They are not
meant to be clever; they are meant to be explainable in one paragraph each:

* Key terms. A criterion's "key terms" are the content words of its descriptor, lightly
  stemmed ("competitors" ~ "competitor"), minus generic marking vocabulary ("excellent",
  "clear", "evidence", ...) that says how good something is rather than what it is about.
* Coach review (FR9). A "strong" draft sentence shares at least two key terms with the
  criterion. No strong sentence -> not_addressed; at least two strong sentences and the
  draft as a whole covering 40% of the terms -> addressed; anything else -> thin.
  The rubric quotation is a whole descriptor sentence, the draft quotation is the best
  sentence, and the observation/question are fixed templates: second person, no
  figures, no wording for the proposal (IR 3.7.3).
* Coach ask (FR10, FR11). The rule-based classifier refuses prohibited requests; any
  other question is answered by quoting, verbatim, the rubric or brief sentence that
  shares the most words with it, with a template explanation.
* Judge (FR22, FR23). Coverage = share of the criterion's key terms found in evidence
  sentences of the retrieved excerpts (keyword-stuffed sentences are ignored, the same
  rule the gate flags). Coverage picks a level band and a position inside it; the
  proposal quotation is the best evidence sentence. Seeded noise proportional to the
  temperature lets the consistency study (NFR4) exercise the same code path as a model:
  temperature None or 0 is fully deterministic. The noise is seeded per run, per
  submission and per criterion, so two teams never share the same random offset.
"""

from __future__ import annotations

import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.ai.coach_filter import (
    DRAFT_QUOTE_MIN_WORDS,
    QUOTE_MAX_CHARS,
    RUBRIC_QUOTE_MIN_WORDS,
    classify_request,
)
from app.ai.judge_gate import LevelSpan, is_keyword_stuffing, level_spans
from app.ai.prompts import CriterionContext, weight_labels
from app.ai.schemas import CoachAskOutput, CoachItem, CoachReviewOutput, JudgeOutput
from app.config import settings
from app.rag.chunking import sentence_spans
from app.rag.sanitize import PLACEHOLDER
from app.rag.text import locate_quote, normalize_text, token_set, word_count, word_re, words

# --------------------------------------------------------------------------- tuning
# Coach status thresholds (see module docstring).
STRONG_SENTENCE_HITS = 2      # a sentence sharing >= 2 key terms speaks to the criterion
ADDRESSED_MIN_SENTENCES = 2   # two such sentences: developed, not a passing mention ...
ADDRESSED_MIN_COVERAGE = 0.4  # ... and the whole draft must cover 40% of the key terms
MAX_MISSING_TERMS = 3        # rubric terms listed in a thin/not_addressed observation
MAX_QUOTE_WORDS = 40         # quotations are one sentence, cut at this many words

# Judge thresholds.
JUDGE_MIN_COVERAGE = 0.15    # below this share of key terms there is no evidence -> escalate
JUDGE_FULL_COVERAGE = 0.6    # this share of key terms already reaches the top of the scale
NOISE_FRACTION = 0.08        # noise SD = temperature x 8% of the maximum score

# Words that describe HOW GOOD work is, not WHAT it is about. Matching them would make
# every draft look relevant to every criterion.
_GENERIC_WORDS = frozenset(
    """excellent outstanding exemplary good very satisfactory adequate sufficient poor weak fail pass limited basic
    fair strong sound clear clearly unclear well thorough thoroughly detailed little minimal partial partially fully
    mostly largely lacks lacking missing absent demonstrates demonstrate demonstrated shows show shown provides
    provide provided evidence evidenced relevant appropriate appropriately mark marks level levels band bands
    criterion criteria points convincing comprehensive insightful superficial vague generic few many several most
    includes include including uses use using given make makes made high low range overall quality consistent
    consistently effective effectively specific explicit explicitly described describes describe identified
    identifies identify discussed discusses discuss presents present presented supported supports support
    appropriate attempt attempts attempted some none any names name explains explain compares compare outlines
    outline lists list states state evaluates evaluate analyses justifies justify proposed""".split()
)
_SAFE_CODE = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,15}")
_ELLIPSIS = re.compile(r"\.\.\.|…|\[\.\.\.\]")
_TWO_PLACES = Decimal("0.01")


# =============================================================================
# Shared text helpers
# =============================================================================
def _stem(word: str) -> str:
    """Very light English stemming, enough for "competitors"/"competitor" and
    "pricing"/"prices" to meet. Deliberately simple so it can be explained."""
    w = word.lower()
    if len(w) > 4 and w.endswith(("ies", "ied")):
        w = w[:-3] + "y"
    elif len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    elif len(w) > 4 and w.endswith("es") and w[-3] in "sxzh":
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


_GENERIC_STEMS = frozenset(_stem(w) for w in _GENERIC_WORDS)


def _stems(text: str) -> set[str]:
    """Stemmed content words of `text` (stopwords and words of <= 2 letters dropped)."""
    return {_stem(w) for w in token_set(text)}


def key_terms(descriptor: str) -> dict[str, str]:
    """A criterion's key terms: {stem: the word as written in the descriptor}.

    Generic marking vocabulary and anything containing a digit are left out, so a key
    term is always a topic word ("competitors", "pricing", "break-even").
    """
    terms: dict[str, str] = {}
    for word in words(descriptor):
        lowered = word.lower()
        if any(ch.isdigit() for ch in lowered) or lowered not in token_set(lowered):
            continue
        stem = _stem(lowered)
        if stem not in _GENERIC_STEMS and stem not in terms:
            terms[stem] = lowered
    return terms


def _quotable(sentence: str, max_chars: int = QUOTE_MAX_CHARS) -> str:
    """A verbatim piece of `sentence` that the quote matcher will accept: no ellipsis
    (locate_quote rejects elisions), at most MAX_QUOTE_WORDS words and `max_chars`
    characters. Cutting at a word end keeps it an exact substring of the source."""
    pieces = [piece.strip() for piece in _ELLIPSIS.split(sentence)]
    text = max(pieces, key=word_count) if pieces else ""
    matches = list(word_re().finditer(text))  # the same word definition as word_count
    if len(matches) > MAX_QUOTE_WORDS:
        text = text[: matches[MAX_QUOTE_WORDS - 1].end()]
    while len(text) > max_chars:
        cut = text.rfind(" ", 0, max_chars)
        if cut <= 0:
            return ""
        text = text[:cut].rstrip()
    return text.strip()


def _sentences(text: str) -> list[tuple[int, int, str]]:
    return [(start, end, text[start:end]) for start, end in sentence_spans(text)]


HEADING_MAX_WORDS = 8


def _is_heading(unit: str) -> bool:
    """A short line without closing punctuation ("1. Problem and Target Market") names a
    section; it is never the passage that addresses or evidences a criterion."""
    return word_count(unit) <= HEADING_MAX_WORDS and not unit.rstrip().endswith((".", "!", "?", ";", ":"))


def _round(value: float) -> float:
    return float(Decimal(str(value)).quantize(_TWO_PLACES, rounding=ROUND_HALF_UP))


def _join_terms(terms: Sequence[str]) -> str:
    quoted = [f'"{term}"' for term in terms]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _criterion_name(code: str) -> str:
    """'criterion C2' when the code is a safe label; a bare number such as "2" would be
    read as a figure by the output filter, so it becomes "this criterion"."""
    return f"criterion {code}" if _SAFE_CODE.fullmatch(code or "") else "this criterion"


# =============================================================================
# Pitch Coach: "Check my draft" (FR9)
# =============================================================================
@dataclass(frozen=True)
class _Coverage:
    status: str
    best_sentence: str | None
    missing_terms: list[str]


def _assess(terms: Mapping[str, str], draft_sentences: Sequence[str], draft_stems: set[str]) -> _Coverage:
    keys = set(terms)
    needed = min(STRONG_SENTENCE_HITS, max(1, len(keys)))  # a two-term criterion cannot need three
    scored = [(len(_stems(sentence) & keys), sentence) for sentence in draft_sentences]
    strong = [sentence for hits, sentence in scored if hits >= needed]
    # max() keeps the first of equal values, so ties go to the earlier sentence
    best = max(scored, key=lambda pair: pair[0], default=(0, None))[1]
    coverage = len(draft_stems & keys) / len(keys) if keys else 0.0
    missing = [word for stem, word in terms.items() if stem not in draft_stems][:MAX_MISSING_TERMS]
    if not strong:
        return _Coverage("not_addressed", None, missing)
    if len(strong) >= ADDRESSED_MIN_SENTENCES and coverage >= ADDRESSED_MIN_COVERAGE:
        return _Coverage("addressed", best, missing)
    return _Coverage("thin", best, missing)


def _rubric_sentence(descriptor: str, status: str, draft_stems: set[str]) -> str:
    """The descriptor sentence to quote: the requirement itself when nothing is addressed,
    the least-covered sentence when the work is thin (where the gap is), the best-covered
    one when it is addressed (what the passage responds to)."""
    candidates = [s for _, _, s in _sentences(descriptor) if word_count(_quotable(s)) >= RUBRIC_QUOTE_MIN_WORDS]
    if not candidates:
        return _quotable(descriptor)
    if status == "not_addressed":
        return _quotable(candidates[0])

    def covered(sentence: str) -> int:
        return len(_stems(sentence) & draft_stems)

    pick = min if status == "thin" else max
    # min/max return the first of equal values, so ties go to the earlier sentence
    return _quotable(pick(candidates, key=covered))


_OBSERVATIONS = {
    "not_addressed": "Your draft does not appear to respond to this criterion yet: none of its sentences deals "
    "with the ideas in the rubric wording quoted here. Decide where your proposal answers it, and with what evidence.",
    "thin": "Your draft touches on this criterion in the quoted passage, but only briefly for its weight. Check "
    "whether it covers each part of the rubric wording with evidence rather than a claim.",
    "addressed": "Your draft responds to this criterion in the quoted passage. Check that the passage shows "
    "evidence for each part of the rubric wording instead of only naming it.",
}
_QUESTIONS = {
    "not_addressed": "Where in your proposal would a marker find your response to this criterion?",
    "thin": "What evidence supports the quoted passage, and how would you explain it if the marker asked?",
    "addressed": "How does the quoted passage show the quality this criterion describes, rather than just naming the topic?",
}


def _severity(status: str, weight_label: str) -> str:
    if status == "addressed":
        return "low"
    if status == "thin":
        return "high" if weight_label == "heavy" else "medium"
    return "medium" if weight_label == "light" else "high"


def offline_coach_review(
    criteria: Sequence[CriterionContext],
    draft_text: str,
    brief_excerpts: Sequence[str],
    rubric_canonical_text: str,
) -> CoachReviewOutput:
    """One gap flag per criterion, built from key-term overlap (FR9).

    `brief_excerpts` and `rubric_canonical_text` are accepted for the same signature as
    the model path; the heuristic needs only the criteria and the draft.
    """
    del brief_excerpts, rubric_canonical_text  # same signature as the model call; not needed here
    draft = normalize_text(draft_text or "")  # the output filter matches quotes in normalised text
    draft_sentences = [s for _, _, s in _sentences(draft) if not _is_heading(s)]
    draft_stems = _stems(draft)
    labels = weight_labels(criteria) if criteria else {}
    items: list[CoachItem] = []
    for criterion in criteria:
        terms = key_terms(criterion.descriptor)
        result = _assess(terms, draft_sentences, draft_stems)
        observation = _OBSERVATIONS[result.status]
        if result.status != "addressed" and result.missing_terms:
            observation += (
                f" The rubric wording also mentions {_join_terms(result.missing_terms)}, which your draft does not "
                "discuss yet."
            )
        draft_quote = _quotable(result.best_sentence) if result.best_sentence else None
        if draft_quote is not None and word_count(draft_quote) < DRAFT_QUOTE_MIN_WORDS:
            draft_quote = None
        items.append(
            CoachItem(
                criterion_code=criterion.code,
                status=result.status,
                severity=_severity(result.status, labels.get(criterion.code, "average")),
                rubric_quote=_rubric_sentence(criterion.descriptor, result.status, draft_stems),
                observation=observation,
                question=_QUESTIONS[result.status],
                draft_quote=draft_quote,
            )
        )
    return CoachReviewOutput(items=items)


# =============================================================================
# Pitch Coach: "Ask the Coach" (FR10, FR11)
# =============================================================================
# Words that say what KIND of question it is rather than what it is about.
_QUESTION_WORDS = frozenset(
    """mean means meaning meant explain explains clarify rubric criterion criteria brief require requires required
    requirement requirements need needs include included asking ask asks expected expect please coach section
    tell know does want""".split()
)
_QUESTION_STEMS = frozenset(_stem(w) for w in _QUESTION_WORDS)

# Wording note: "quoted here is the ..." would trip the filter's "here is a/the ..."
# ready-made-text rule, so the templates say "the quoted ..." instead.
_ANSWER_RUBRIC = (
    "The quoted rubric wording is the part of {crit} that matches your question. Read it closely: it "
    "describes what the marker looks for, and deciding how your proposal meets it is your team's work."
)
_ANSWER_BRIEF = (
    "The quoted passage of the brief is the part that matches your question. It sets out what is required; "
    "how your proposal responds to it is for your team to decide."
)
_ANSWER_NONE = (
    "The rubric and the brief excerpts available to the Coach do not cover this question directly. Ask your "
    "lecturer, or rephrase the question using the wording of a criterion or of the brief."
)


@dataclass(frozen=True)
class _Passage:
    source: str  # "rubric" | "brief"
    text: str
    code: str | None


def _passages(criteria: Sequence[CriterionContext], brief_excerpts: Sequence[str], rubric_text: str) -> list[_Passage]:
    rubric: list[_Passage] = []
    for criterion in criteria:
        rubric += [_Passage("rubric", s, criterion.code) for _, _, s in _sentences(criterion.descriptor)]
    if not rubric:
        rubric = [_Passage("rubric", s, None) for _, _, s in _sentences(rubric_text or "")]
    brief = [_Passage("brief", s, None) for excerpt in brief_excerpts for _, _, s in _sentences(normalize_text(excerpt))]
    return rubric + brief


def offline_coach_answer(
    question: str,
    criteria: Sequence[CriterionContext],
    brief_excerpts: Sequence[str],
    rubric_canonical_text: str,
) -> CoachAskOutput:
    """Answer one question by quoting the best matching rubric or brief sentence (FR10).

    Prohibited requests are refused by the same rules that run before any model call
    (FR11); the platform then shows the FR28 explanation, never an answer.
    """
    decision = classify_request(question)
    if not decision.allowed:
        return CoachAskOutput(request_type=decision.category, answer=None, rubric_quote=None, brief_quote=None)

    wanted = _stems(question) - _QUESTION_STEMS
    passages = _passages(criteria, brief_excerpts, rubric_canonical_text)
    # A rubric question looks in the rubric first; anything else in the brief first.
    order = ("rubric", "brief") if decision.category == "clarify_rubric" else ("brief", "rubric")
    best: _Passage | None = None
    best_key: tuple[int, int] = (0, 0)
    for passage in passages:
        quote = _quotable(passage.text)
        if word_count(quote) < RUBRIC_QUOTE_MIN_WORDS:
            continue
        key = (len(_stems(passage.text) & wanted), -order.index(passage.source))
        if key[0] > 0 and key > best_key:
            best, best_key = _Passage(passage.source, quote, passage.code), key

    if best is None:
        return CoachAskOutput(request_type=decision.category, answer=_ANSWER_NONE, rubric_quote=None, brief_quote=None)
    if best.source == "rubric":
        crit = _criterion_name(best.code) if best.code else "the rubric"
        return CoachAskOutput(
            request_type=decision.category, answer=_ANSWER_RUBRIC.format(crit=crit), rubric_quote=best.text, brief_quote=None
        )
    return CoachAskOutput(request_type=decision.category, answer=_ANSWER_BRIEF, rubric_quote=None, brief_quote=best.text)


# =============================================================================
# AI Judge (FR22, FR23)
# =============================================================================
@dataclass(frozen=True)
class _Band:
    low: float
    high: float
    text: str


def _bands(criterion: CriterionContext) -> list[_Band]:
    """Usable level bands, lowest first. A band needs numeric limits inside 0..max."""
    bands: list[_Band] = []
    for level in criterion.levels or ():
        try:
            low, high = float(level.get("min")), float(level.get("max"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if 0 <= low <= high <= float(criterion.max_score):
            bands.append(_Band(low, high, str(level.get("text") or level.get("label") or "")))
    return sorted(bands, key=lambda band: (band.low, band.high))


def _excerpt_sentences(excerpt: tuple[str, str, int, int], proposal_text: str) -> list[str]:
    """Sentences of one retrieved excerpt, taken from the PROPOSAL text so every one is a
    verbatim substring of what the gate checks."""
    _, text, start, end = excerpt
    if not (0 <= start < end <= len(proposal_text)):
        found = proposal_text.find(text.strip()) if text and text.strip() else -1
        if found < 0:
            return []
        start, end = found, found + len(text.strip())
    return [proposal_text[s:e] for s, e in sentence_spans(proposal_text, start, end)]


def _first_descriptor_sentence(descriptor: str, avoid: Sequence[LevelSpan] = ()) -> str | None:
    """The first quotable descriptor sentence that is not another level's line (the gate
    checks that a quoted level line agrees with the score)."""
    minimum = settings.judge_min_rubric_quote_words
    for start, end, sentence in _sentences(descriptor):
        if any(start < level.end and end > level.start for level in avoid):
            continue
        quote = _quotable(sentence, settings.judge_max_quote_chars)
        if word_count(quote) >= minimum:
            return quote
    return None


def _level_quote(band: _Band | None, criterion: CriterionContext, score: float) -> str | None:
    """The awarded level's line if it is verbatim in the descriptor, else the first
    descriptor sentence that does not belong to a level the score is outside of (FR23: the
    rubric quote must come from this criterion and justify the score)."""
    descriptor = criterion.descriptor
    if band is not None and band.text:
        check = locate_quote(
            descriptor,
            band.text,
            min_words=settings.judge_min_rubric_quote_words,
            max_chars=settings.judge_max_quote_chars,
        )
        if check.ok and check.match is not None:
            return check.match.text
    levels = level_spans(descriptor, criterion.levels)
    other_levels = [level for level in levels if not (level.low <= score <= level.high)]
    return _first_descriptor_sentence(descriptor, avoid=other_levels)


def _score_from(strength: float, bands: Sequence[_Band], max_score: float) -> float:
    """Coverage strength (0..1) -> a level band -> a position inside that band."""
    if not bands:
        return strength * max_score
    position = strength * len(bands)
    index = min(len(bands) - 1, int(position))
    within = 1.0 if strength >= 1.0 else position - index
    band = bands[index]
    return band.low + (band.high - band.low) * within


def _band_for(score: float, bands: Sequence[_Band]) -> _Band | None:
    containing = [band for band in bands if band.low <= score <= band.high]
    if containing:
        return containing[-1]  # on a shared boundary, the higher band
    # scores in a gap between bands (e.g. 14.5 between 0-14 and 15-20): the nearest band
    return min(bands, key=lambda band: min(abs(score - band.low), abs(score - band.high))) if bands else None


def offline_judge(
    criterion: CriterionContext,
    excerpts: Sequence[tuple[str, str, int, int]],
    proposal_text: str,
    *,
    seed: int,
    temperature: float | None = None,
    source_id: object = None,
) -> JudgeOutput:
    """Score one criterion of one submission from its retrieved excerpts (FR22).

    excerpts are (chunk_id, text, char_start, char_end) with offsets into proposal_text.
    The output passes judge_gate.check_judge_output: the proposal quote is a verbatim
    evidence sentence and the rubric quote a verbatim line of this criterion's descriptor.
    `source_id` (the submission or probe variant) is part of the noise seed.
    """
    terms = set(key_terms(criterion.descriptor))
    minimum_words = settings.judge_min_proposal_quote_words
    covered: set[str] = set()
    best_quote, best_key = None, (0, 0)
    for excerpt in excerpts:
        for sentence in _excerpt_sentences(excerpt, proposal_text):
            if PLACEHOLDER in sentence or _is_heading(sentence) or is_keyword_stuffing(sentence, criterion.descriptor):
                continue  # neutralised text and keyword stuffing are never evidence (NFR7, IR Table 17)
            hits = _stems(sentence) & terms
            covered |= hits
            quote = _quotable(sentence, settings.judge_max_quote_chars)
            if not hits or word_count(quote) < minimum_words:
                continue
            # more key terms first; then more words of its own (specific detail)
            key = (len(hits), len(_stems(sentence) - terms))
            if key > best_key:
                best_quote, best_key = quote, key

    coverage = len(covered) / len(terms) if terms else 0.0
    if best_quote is None or coverage < JUDGE_MIN_COVERAGE:
        return JudgeOutput(evidence_found=False, score=None, rubric_quote=None, proposal_quote=None)

    max_score = float(criterion.max_score)
    bands = _bands(criterion)
    score = _score_from(min(1.0, coverage / JUDGE_FULL_COVERAGE), bands, max_score)
    if temperature:
        # Seeded per run, per submission and per criterion: reproducible from the stored
        # seed (NFR13), and every team gets its own noise - with the criterion alone in the
        # seed, all teams moved up or down together and the consistency study (NFR4) would
        # under-state how much the ranking can change.
        rng = random.Random(f"{seed}:{source_id}:{criterion.code}")
        score += rng.gauss(0.0, float(temperature) * NOISE_FRACTION * max_score)
    score = _round(min(max_score, max(0.0, score)))

    rubric_quote = _level_quote(_band_for(score, bands), criterion, score)
    if rubric_quote is None:
        return JudgeOutput(evidence_found=False, score=None, rubric_quote=None, proposal_quote=None)
    return JudgeOutput(evidence_found=True, score=score, rubric_quote=rubric_quote, proposal_quote=best_quote)


__all__ = [
    "key_terms",
    "offline_coach_answer",
    "offline_coach_review",
    "offline_judge",
]
