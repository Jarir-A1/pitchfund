"""The AI Judge's deterministic evidence gate (IR 3.7.4; FR22-FR24, NFR4, SPEC 4.9).

The Judge model is never trusted on its own word. Every answer it gives for one
(submission, criterion) task passes through `check_judge_output()` before a score is
stored, and the gate is "decidedly unintelligent" on purpose: it only checks facts a
program can check exactly.

1. evidence_found must be true. When the model itself says there is no evidence the
   task escalates to the lecturer immediately (SPEC 4.9) - a weak or invented quote is
   worse than an honest "I could not find it".
2. The score must be a number from 0 to the criterion's maximum. It is rounded to two
   decimals (SPEC 3: "Scores = numbers (2 dp max)") BEFORE the range check, so 25.004
   on a 25-mark criterion is 25.00, not a failure.
3. The rubric quotation must appear character for character inside THIS criterion's
   descriptor span of the canonical rubric (FR23). Quoting another criterion's level
   line is a different failure ("outside_criterion") from misquoting, because the retry
   instruction that fixes it is different.
4. The proposal quotation must appear character for character in the submission's
   proposal text (FR23), be long enough to be evidence and short enough to be ONE
   decisive passage. When the passage occurs more than once, the occurrence inside a
   retrieved chunk wins, because that is the text the model was shown.

Both matches come from `rag.text.locate_quote`, so the stored quotation is always the
EXACT source substring at the matched offsets - the judge_scores trigger re-verifies it.

On top of pass/fail the gate raises two review flags (SPEC 4.9). They never block a
score; they tell the lecturer where to look first:
* `possible_keyword_stuffing` - the proposal quotation mostly repeats the rubric's own
  vocabulary (overlap >= 0.6) and adds almost nothing of its own (IR Table 17).
* `quote_near_neutralised_text` - the quotation sits on or right next to a passage the
  sanitiser replaced (NFR7), i.e. next to an attempted prompt injection.

When a check fails, `stricter_instruction(reason)` turns the reason code into one
precise sentence for the retry prompt (FR24, prompts.judge_prompt).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from app.ai.schemas import JudgeOutput
from app.config import settings
from app.rag.text import QuoteCheck, QuoteMatch, locate_quote, overlap_ratio, token_set

# --------------------------------------------------------------------------- reason codes
NO_EVIDENCE = "no_evidence"
INVALID_SCORE = "invalid_score"
RUBRIC_QUOTE_MISSING = "rubric_quote_missing"
RUBRIC_QUOTE_ELIDED = "rubric_quote_elided"
RUBRIC_QUOTE_TOO_SHORT = "rubric_quote_too_short"
RUBRIC_QUOTE_TOO_LONG = "rubric_quote_too_long"
RUBRIC_QUOTE_NOT_FOUND = "rubric_quote_not_found"
RUBRIC_QUOTE_OUTSIDE_CRITERION = "rubric_quote_outside_criterion"
PROPOSAL_QUOTE_MISSING = "proposal_quote_missing"
PROPOSAL_QUOTE_ELIDED = "proposal_quote_elided"
PROPOSAL_QUOTE_TOO_SHORT = "proposal_quote_too_short"
PROPOSAL_QUOTE_TOO_LONG = "proposal_quote_too_long"
PROPOSAL_QUOTE_NOT_FOUND = "proposal_quote_not_found"

# Every code the gate can return, in the order the checks run. prompts.judge_prompt uses
# this tuple to recognise a gate reason and expand it with stricter_instruction().
GATE_REASONS: tuple[str, ...] = (
    NO_EVIDENCE,
    INVALID_SCORE,
    RUBRIC_QUOTE_MISSING,
    RUBRIC_QUOTE_ELIDED,
    RUBRIC_QUOTE_TOO_SHORT,
    RUBRIC_QUOTE_TOO_LONG,
    RUBRIC_QUOTE_NOT_FOUND,
    RUBRIC_QUOTE_OUTSIDE_CRITERION,
    PROPOSAL_QUOTE_MISSING,
    PROPOSAL_QUOTE_ELIDED,
    PROPOSAL_QUOTE_TOO_SHORT,
    PROPOSAL_QUOTE_TOO_LONG,
    PROPOSAL_QUOTE_NOT_FOUND,
)

# --------------------------------------------------------------------------- review flags
FLAG_KEYWORD_STUFFING = "possible_keyword_stuffing"
FLAG_NEAR_NEUTRALISED = "quote_near_neutralised_text"

# SPEC 4.9: "proposal quote mostly rubric vocabulary, overlap >= 0.6".
STUFFING_MIN_OVERLAP = 0.6
# ... and it adds at most this many content words of its own. A genuine passage that
# happens to reuse the rubric's terms still brings its own facts (a survey, a price, a
# competitor's name), so it clears this bar easily; a stuffed sentence does not.
STUFFING_MAX_NEW_WORDS = 3
# How close (in characters) to a neutralised span a quotation counts as "near" it. An
# injection usually sits in the same or the next sentence as the passage it wants
# rewarded, and one short sentence is roughly this long.
NEUTRALISED_NEAR_CHARS = 60

_TWO_PLACES = Decimal("0.01")

# Plain-English explanations for the failure log and the lecturer's review screen.
_MESSAGES: Mapping[str, str] = {
    NO_EVIDENCE: "The Judge found no passage in the proposal that demonstrates this criterion.",
    INVALID_SCORE: "The Judge's score was missing or outside the criterion's range.",
    RUBRIC_QUOTE_MISSING: "The Judge did not quote the rubric.",
    RUBRIC_QUOTE_ELIDED: "The Judge's rubric quotation skipped words with an ellipsis.",
    RUBRIC_QUOTE_TOO_SHORT: "The Judge's rubric quotation was too short to identify a level.",
    RUBRIC_QUOTE_TOO_LONG: "The Judge's rubric quotation was longer than one level line.",
    RUBRIC_QUOTE_NOT_FOUND: "The Judge's rubric quotation does not appear word for word in the rubric.",
    RUBRIC_QUOTE_OUTSIDE_CRITERION: "The Judge quoted a different criterion's part of the rubric.",
    PROPOSAL_QUOTE_MISSING: "The Judge did not quote the proposal.",
    PROPOSAL_QUOTE_ELIDED: "The Judge's proposal quotation skipped words with an ellipsis.",
    PROPOSAL_QUOTE_TOO_SHORT: "The Judge's proposal quotation was too short to count as evidence.",
    PROPOSAL_QUOTE_TOO_LONG: "The Judge's proposal quotation was longer than one decisive passage.",
    PROPOSAL_QUOTE_NOT_FOUND: "The Judge's proposal quotation does not appear word for word in the proposal.",
}

# locate_quote's reasons -> this module's codes, per quotation.
_RUBRIC_CODES: Mapping[str, str] = {
    "empty": RUBRIC_QUOTE_MISSING,
    "elided": RUBRIC_QUOTE_ELIDED,
    "too_short": RUBRIC_QUOTE_TOO_SHORT,
    "too_long": RUBRIC_QUOTE_TOO_LONG,
    "not_found": RUBRIC_QUOTE_NOT_FOUND,
    "outside_span": RUBRIC_QUOTE_OUTSIDE_CRITERION,
}
_PROPOSAL_CODES: Mapping[str, str] = {
    "empty": PROPOSAL_QUOTE_MISSING,
    "elided": PROPOSAL_QUOTE_ELIDED,
    "too_short": PROPOSAL_QUOTE_TOO_SHORT,
    "too_long": PROPOSAL_QUOTE_TOO_LONG,
    "not_found": PROPOSAL_QUOTE_NOT_FOUND,
    # the proposal check has no `within`, so outside_span cannot happen; map it safely
    "outside_span": PROPOSAL_QUOTE_NOT_FOUND,
}


@dataclass(frozen=True)
class GateResult:
    """The gate's verdict on one Judge answer.

    ok              True only when every check passed (the score may be stored as verified)
    reason          the FIRST failing check's code (None when ok) - drives the retry prompt
    message         plain-English explanation (failure_log, lecturer review screen)
    score           the score rounded to 2 dp when it was valid, else None
    rubric_match    exact rubric substring + offsets into rubrics.canonical_text, if verified
    proposal_match  exact proposal substring + offsets into submissions.proposal_text, if verified
    flags           review flags (SPEC 4.9); they never make ok False
    problems        every failing code, in check order (reason == problems[0])
    """

    ok: bool
    reason: str | None
    message: str
    score: float | None = None
    rubric_match: QuoteMatch | None = None
    proposal_match: QuoteMatch | None = None
    flags: list[str] = field(default_factory=list)
    problems: tuple[str, ...] = ()

    def as_failure(self, attempt: int | None = None) -> dict[str, Any]:
        """One entry for judge_scores.failure_log (JSON-safe)."""
        entry: dict[str, Any] = {"reason": self.reason, "message": self.message, "problems": list(self.problems)}
        if attempt is not None:
            entry["attempt"] = attempt
        return entry


# =============================================================================
# Individual checks
# =============================================================================
def _as_decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def round_score(value: Any) -> Decimal | None:
    """A score rounded half-up to 2 dp (the judge_scores.score column is NUMERIC(6,2)),
    or None when it is not a finite number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    number = _as_decimal(value)
    return None if number is None else number.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def _check_score(score: Any, max_score: Any) -> float | None:
    rounded = round_score(score)
    maximum = _as_decimal(max_score)
    if rounded is None or maximum is None or rounded < 0 or rounded > maximum:
        return None
    return float(rounded)


def is_keyword_stuffing(quote: str, descriptor: str) -> bool:
    """True when `quote` is mostly the rubric's own vocabulary and adds little else
    (SPEC 4.9 / IR Table 17). Shared with the offline judge so both agree on what
    does not count as evidence."""
    if not quote or not descriptor:
        return False
    new_words = token_set(quote) - token_set(descriptor)
    return overlap_ratio(quote, descriptor) >= STUFFING_MIN_OVERLAP and len(new_words) <= STUFFING_MAX_NEW_WORDS


def _span_of(span: Any) -> tuple[int, int] | None:
    """Accept (start, end) tuples or sanitiser records ({"start": .., "end": ..})."""
    try:
        if isinstance(span, Mapping):
            return int(span["start"]), int(span["end"])
        start, end = span
        return int(start), int(end)
    except (KeyError, TypeError, ValueError):
        return None


def near_neutralised(match: QuoteMatch, neutralised_spans: Sequence[Any] | None) -> bool:
    """Does the quotation overlap, or sit within NEUTRALISED_NEAR_CHARS of, a span the
    sanitiser replaced (NFR7)?"""
    for raw in neutralised_spans or ():
        span = _span_of(raw)
        if span is None:
            continue
        start, end = span
        if match.start < end + NEUTRALISED_NEAR_CHARS and match.end > start - NEUTRALISED_NEAR_CHARS:
            return True
    return False


def _quote_failure(check: QuoteCheck, codes: Mapping[str, str], missing_code: str) -> str:
    return codes.get(check.reason or "", missing_code)


# =============================================================================
# The gate
# =============================================================================
def check_judge_output(
    output: JudgeOutput,
    *,
    rubric_canonical_text: str,
    criterion_span: tuple[int, int],
    proposal_text: str,
    max_score: float | Decimal,
    criterion_descriptor: str,
    retrieved_spans: Sequence[tuple[int, int]] | None = None,
    neutralised_spans: Sequence[Any] | None = None,
) -> GateResult:
    """Apply the evidence gate to one Judge answer (IR 3.7.4, FR23, SPEC 4.9).

    criterion_span      the criterion's DESCRIPTOR span [char_start, char_end) in
                        rubric_canonical_text - the only place a rubric quote may come from
    proposal_text       the submission's normalised and sanitised proposal text
    retrieved_spans     (start, end) of the chunks shown to the model, preferred when the
                        quoted passage occurs more than once
    neutralised_spans   spans the sanitiser replaced, as (start, end) or {"start", "end"}
    """
    if not output.evidence_found:
        # The model says it found nothing: escalate at once (SPEC 4.9), no retry.
        return GateResult(False, NO_EVIDENCE, _MESSAGES[NO_EVIDENCE], problems=(NO_EVIDENCE,))

    problems: list[str] = []

    score = _check_score(output.score, max_score)
    if score is None:
        problems.append(INVALID_SCORE)

    rubric_match: QuoteMatch | None = None
    rubric = locate_quote(
        rubric_canonical_text,
        output.rubric_quote or "",
        min_words=settings.judge_min_rubric_quote_words,
        max_chars=settings.judge_max_quote_chars,
        within=criterion_span,
    )
    if rubric.ok:
        rubric_match = rubric.match
    else:
        problems.append(_quote_failure(rubric, _RUBRIC_CODES, RUBRIC_QUOTE_MISSING))

    proposal_match: QuoteMatch | None = None
    proposal = locate_quote(
        proposal_text,
        output.proposal_quote or "",
        min_words=settings.judge_min_proposal_quote_words,
        max_chars=settings.judge_max_quote_chars,
        prefer=list(retrieved_spans) if retrieved_spans else None,
    )
    if proposal.ok:
        proposal_match = proposal.match
    else:
        problems.append(_quote_failure(proposal, _PROPOSAL_CODES, PROPOSAL_QUOTE_MISSING))

    flags: list[str] = []
    if proposal_match is not None:
        if is_keyword_stuffing(proposal_match.text, criterion_descriptor):
            flags.append(FLAG_KEYWORD_STUFFING)
        if near_neutralised(proposal_match, neutralised_spans):
            flags.append(FLAG_NEAR_NEUTRALISED)

    if problems:
        reason = problems[0]
        return GateResult(False, reason, _MESSAGES[reason], score, rubric_match, proposal_match, flags, tuple(problems))
    return GateResult(
        True, None, "Both quotations were verified and the score is in range.", score, rubric_match, proposal_match, flags
    )


# =============================================================================
# Retry instructions (FR24)
# =============================================================================
def _number(value: float | None) -> str:
    if value is None:
        return "the criterion's maximum"
    return str(int(value)) if float(value).is_integer() else f"{float(value):.2f}".rstrip("0").rstrip(".")


def stricter_instruction(reason: str, *, max_score: float | None = None) -> str:
    """One precise sentence telling the model what to fix on the next attempt (FR24).

    Unknown reasons get a general reminder of every rule rather than an error, so a new
    failure type can never break a judging run.
    """
    rubric_words = settings.judge_min_rubric_quote_words
    proposal_words = settings.judge_min_proposal_quote_words
    max_chars = settings.judge_max_quote_chars
    exact = "same words, numbers, capitals and punctuation, with nothing added, removed or corrected"
    instructions = {
        NO_EVIDENCE: "If no excerpt demonstrates the criterion, return evidence_found false with every other field "
        "null; otherwise return evidence_found true with a score and both quotations.",
        INVALID_SCORE: f"Give score as one number from 0 to {_number(max_score)} with at most two decimals, "
        "consistent with the level you quote.",
        RUBRIC_QUOTE_MISSING: f"Fill rubric_quote with at least {rubric_words} consecutive words copied exactly from "
        "this criterion's rubric text.",
        RUBRIC_QUOTE_ELIDED: "Your rubric_quote skipped words with an ellipsis; copy one continuous phrase from this "
        "criterion's rubric text, with no \"...\".",
        RUBRIC_QUOTE_TOO_SHORT: f"Your rubric_quote was too short; copy at least {rubric_words} consecutive words "
        "from this criterion's rubric text.",
        RUBRIC_QUOTE_TOO_LONG: f"Your rubric_quote was too long; copy only the level line that matches your score, "
        f"at most {max_chars} characters.",
        RUBRIC_QUOTE_NOT_FOUND: f"Your rubric_quote does not appear in this criterion's rubric text; copy it "
        f"character for character ({exact}).",
        RUBRIC_QUOTE_OUTSIDE_CRITERION: "Your rubric_quote came from a different criterion; quote only from the "
        "kind=rubric block of THIS criterion in the message.",
        PROPOSAL_QUOTE_MISSING: f"Fill proposal_quote with one continuous passage of at least {proposal_words} words "
        "copied exactly from one proposal excerpt.",
        PROPOSAL_QUOTE_ELIDED: "Your proposal_quote skipped words with an ellipsis; copy ONE continuous passage from "
        "one excerpt, with no \"...\" and no joining of separate sentences.",
        PROPOSAL_QUOTE_TOO_SHORT: f"Your proposal_quote was too short to be evidence; copy at least {proposal_words} "
        "consecutive words from one proposal excerpt.",
        PROPOSAL_QUOTE_TOO_LONG: f"Your proposal_quote was too long; copy only the decisive passage, at most "
        f"{max_chars} characters.",
        PROPOSAL_QUOTE_NOT_FOUND: f"Your proposal_quote does not appear in the proposal; copy it character for "
        f"character from one excerpt ({exact}).",
    }
    return instructions.get(
        reason,
        "Follow every rule: a score from 0 to the maximum, and both quotations copied character for character.",
    )


__all__ = [
    "FLAG_KEYWORD_STUFFING",
    "FLAG_NEAR_NEUTRALISED",
    "GATE_REASONS",
    "INVALID_SCORE",
    "NO_EVIDENCE",
    "PROPOSAL_QUOTE_ELIDED",
    "PROPOSAL_QUOTE_MISSING",
    "PROPOSAL_QUOTE_NOT_FOUND",
    "PROPOSAL_QUOTE_TOO_LONG",
    "PROPOSAL_QUOTE_TOO_SHORT",
    "RUBRIC_QUOTE_ELIDED",
    "RUBRIC_QUOTE_MISSING",
    "RUBRIC_QUOTE_NOT_FOUND",
    "RUBRIC_QUOTE_OUTSIDE_CRITERION",
    "RUBRIC_QUOTE_TOO_LONG",
    "RUBRIC_QUOTE_TOO_SHORT",
    "GateResult",
    "check_judge_output",
    "is_keyword_stuffing",
    "near_neutralised",
    "round_score",
    "stricter_instruction",
]
