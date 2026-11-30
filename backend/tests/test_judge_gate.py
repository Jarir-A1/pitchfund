"""The Judge's deterministic evidence gate (IR 3.7.4; FR23, FR24, SPEC 4.9)."""

from __future__ import annotations

import pytest

from app.ai import judge_gate as gate
from app.ai.prompts import CriterionContext, judge_prompt
from app.ai.schemas import JudgeOutput
from app.config import settings

RUBRIC = (
    "C1 Target Market\n"
    "Identifies the target market and supports its size with research evidence.\n"
    "Excellent: A specific target market backed by survey or interview evidence.\n"
    "C2 Competitors\n"
    "Names direct competitors and compares their prices with the proposed business."
)
C1_SPAN = (RUBRIC.index("Identifies"), RUBRIC.index("\nC2"))
DESCRIPTOR = RUBRIC[C1_SPAN[0] : C1_SPAN[1]]
PROPOSAL = (
    "Campus Breakfast Box\n\n"
    "We surveyed 120 undergraduate students in March and 64% said they skip breakfast before class.\n\n"
    "Our target market is students living in the campus hostels who attend morning lectures.\n\n"
    "We surveyed 120 undergraduate students in March and 64% said they skip breakfast before class."
)
EVIDENCE = "We surveyed 120 undergraduate students in March and 64% said they skip breakfast before class."
LEVEL_LINE = "A specific target market backed by survey or interview evidence."


def _check(**changes: object) -> gate.GateResult:
    answer: dict[str, object] = {
        "evidence_found": True,
        "score": 21,
        "rubric_quote": LEVEL_LINE,
        "proposal_quote": EVIDENCE,
    }
    options: dict[str, object] = {}
    for key in ("retrieved_spans", "neutralised_spans", "max_score"):
        if key in changes:
            options[key] = changes.pop(key)
    answer.update(changes)
    return gate.check_judge_output(
        JudgeOutput.model_validate(answer),
        rubric_canonical_text=RUBRIC,
        criterion_span=C1_SPAN,
        proposal_text=PROPOSAL,
        max_score=options.pop("max_score", 25),
        criterion_descriptor=DESCRIPTOR,
        **options,  # type: ignore[arg-type]
    )


def test_valid_answer_passes_with_exact_offsets() -> None:
    result = _check(score=18.456)
    assert result.ok and result.reason is None and result.flags == []
    assert result.score == 18.46  # rounded half-up to 2 dp before storage
    rubric, proposal = result.rubric_match, result.proposal_match
    assert RUBRIC[rubric.start : rubric.end] == rubric.text
    assert C1_SPAN[0] <= rubric.start and rubric.end <= C1_SPAN[1]
    assert PROPOSAL[proposal.start : proposal.end] == EVIDENCE[:-1]  # edge punctuation is not part of a quote


def test_whitespace_and_edge_punctuation_are_forgiven() -> None:
    result = _check(proposal_quote="We surveyed 120 undergraduate\nstudents in March and 64% said they skip breakfast before class")
    assert result.ok
    assert result.proposal_match.text == EVIDENCE[:-1]  # the stored text is the source substring


def test_no_evidence_escalates_immediately() -> None:
    result = gate.check_judge_output(
        JudgeOutput(evidence_found=False, score=None, rubric_quote=None, proposal_quote=None),
        rubric_canonical_text=RUBRIC,
        criterion_span=C1_SPAN,
        proposal_text=PROPOSAL,
        max_score=25,
        criterion_descriptor=DESCRIPTOR,
    )
    assert not result.ok and result.reason == gate.NO_EVIDENCE


@pytest.mark.parametrize("score", [None, -1, 25.01, 30])
def test_score_outside_range_is_rejected(score: float | None) -> None:
    result = _check(score=score)
    assert result.reason == gate.INVALID_SCORE and result.score is None


def test_score_rounding_happens_before_range_check() -> None:
    assert _check(score=25.004).score == 25.0


@pytest.mark.parametrize(
    ("rubric_quote", "reason"),
    [
        (None, gate.RUBRIC_QUOTE_MISSING),
        ("A specific target market ... evidence.", gate.RUBRIC_QUOTE_ELIDED),
        ("target market", gate.RUBRIC_QUOTE_TOO_SHORT),
        ("A specific target market supported by survey evidence.", gate.RUBRIC_QUOTE_NOT_FOUND),
        ("compares their prices with the proposed business", gate.RUBRIC_QUOTE_OUTSIDE_CRITERION),
    ],
)
def test_rubric_quote_rules(rubric_quote: str | None, reason: str) -> None:
    result = _check(rubric_quote=rubric_quote)
    assert not result.ok and result.reason == reason
    assert result.proposal_match is not None  # other checks still ran (for the failure log)


@pytest.mark.parametrize(
    ("proposal_quote", "reason"),
    [
        (None, gate.PROPOSAL_QUOTE_MISSING),
        ("We surveyed 120 students ... before class.", gate.PROPOSAL_QUOTE_ELIDED),
        ("skip breakfast before class", gate.PROPOSAL_QUOTE_TOO_SHORT),
        ("We surveyed 200 undergraduate students in March and most skip breakfast.", gate.PROPOSAL_QUOTE_NOT_FOUND),
    ],
)
def test_proposal_quote_rules(proposal_quote: str | None, reason: str) -> None:
    result = _check(proposal_quote=proposal_quote)
    assert not result.ok and result.reason == reason


def test_overlong_proposal_quote_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "judge_max_quote_chars", 40)
    assert gate.PROPOSAL_QUOTE_TOO_LONG in _check().problems


def test_first_failure_is_the_reason_and_all_are_listed() -> None:
    result = _check(score=99, proposal_quote="not in the proposal at all, honestly")
    assert result.reason == gate.INVALID_SCORE
    assert result.problems == (gate.INVALID_SCORE, gate.PROPOSAL_QUOTE_NOT_FOUND)
    assert result.as_failure(attempt=2)["attempt"] == 2


def test_retrieved_span_is_preferred_for_repeated_passage() -> None:
    second = PROPOSAL.rindex(EVIDENCE)
    result = _check(retrieved_spans=[(second, len(PROPOSAL))])
    assert result.proposal_match.start == second


def test_keyword_stuffing_is_flagged_not_rejected() -> None:
    stuffed = "Identifies the target market and supports its size with research evidence."
    proposal = PROPOSAL + "\n\n" + stuffed
    result = gate.check_judge_output(
        JudgeOutput(evidence_found=True, score=20, rubric_quote=LEVEL_LINE, proposal_quote=stuffed),
        rubric_canonical_text=RUBRIC,
        criterion_span=C1_SPAN,
        proposal_text=proposal,
        max_score=25,
        criterion_descriptor=DESCRIPTOR,
    )
    assert result.ok and result.flags == [gate.FLAG_KEYWORD_STUFFING]
    assert not gate.is_keyword_stuffing(EVIDENCE, DESCRIPTOR)  # a genuine passage is not


@pytest.mark.parametrize("span_form", ["tuple", "record"])
def test_quote_near_neutralised_text_is_flagged(span_form: str) -> None:
    start = PROPOSAL.index(EVIDENCE) + len(EVIDENCE) + 10
    span = (start, start + 30) if span_form == "tuple" else {"start": start, "end": start + 30, "rule": "x"}
    assert _check(neutralised_spans=[span]).flags == [gate.FLAG_NEAR_NEUTRALISED]
    far = len(PROPOSAL) + 500
    assert _check(neutralised_spans=[(far, far + 30)]).flags == []


@pytest.mark.parametrize("reason", gate.GATE_REASONS)
def test_every_reason_has_a_specific_retry_instruction(reason: str) -> None:
    text = gate.stricter_instruction(reason, max_score=25)
    assert text.endswith(".") and "Follow every rule" not in text


def test_retry_prompt_includes_the_stricter_instruction() -> None:
    criterion = CriterionContext(code="C1", title="Target Market", max_score=25, weight=0.25, descriptor=DESCRIPTOR)
    prompt = judge_prompt(criterion, [("k1", EVIDENCE)], attempt=2, previous_failure=gate.INVALID_SCORE)
    assert gate.stricter_instruction(gate.INVALID_SCORE, max_score=25) in prompt.user
    assert "from 0 to 25" in prompt.user


# =============================================================================
# Level bands: the score must agree with the quoted level line (FR23)
# =============================================================================
BANDED = (
    "C1 - Market analysis (max 25 points, weight 100%)\n"
    "Assesses the target market and its size with research.\n"
    "Excellent (21-25): Target segment precisely defined with survey evidence.\n"
    "Good (14-20): Target segment defined but the evidence is partly missing.\n"
    "Weak (0-13): Market described in general terms only.\n\n"
)
BANDED_SPAN = (BANDED.index("Assesses"), BANDED.index("\n\n"))
LEVELS = (
    {"label": "Excellent", "min": 21, "max": 25, "text": "Target segment precisely defined with survey evidence."},
    {"label": "Good", "min": 14, "max": 20, "text": "Target segment defined but the evidence is partly missing."},
    {"label": "Weak", "min": 0, "max": 13, "text": "Market described in general terms only."},
)


def _banded(score: float, rubric_quote: str, levels: object = LEVELS) -> gate.GateResult:
    answer = {"evidence_found": True, "score": score, "rubric_quote": rubric_quote, "proposal_quote": EVIDENCE}
    return gate.check_judge_output(
        JudgeOutput.model_validate(answer),
        rubric_canonical_text=BANDED,
        criterion_span=BANDED_SPAN,
        proposal_text=PROPOSAL,
        max_score=25,
        criterion_descriptor=BANDED[BANDED_SPAN[0] : BANDED_SPAN[1]],
        levels=levels,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("score", "quote"),
    [
        (22, "Target segment precisely defined with survey evidence"),
        (20.5, "Target segment precisely defined with survey evidence"),  # in the gap 20-21: either neighbour
        (13.5, "Target segment defined but the evidence is partly missing"),
        (5, "Assesses the target market and its size"),  # general wording, not a level line: not checked
        (15, "Good (14-20): Target segment defined"),  # quoting the label belongs to the level too
    ],
)
def test_score_consistent_with_the_quoted_level_passes(score: float, quote: str) -> None:
    assert _banded(score, quote).ok


def test_score_outside_the_quoted_level_is_a_gate_failure() -> None:
    result = _banded(15, "Target segment precisely defined with survey evidence")
    assert not result.ok and result.reason == gate.SCORE_OUTSIDE_LEVEL
    assert "Excellent 21-25" in result.message and "Score 15" in result.message
    assert _banded(13.5, "Target segment precisely defined with survey evidence").reason == gate.SCORE_OUTSIDE_LEVEL
    assert _banded(15, "Target segment precisely defined with survey evidence", levels=None).ok  # no bands parsed


def test_band_failure_has_its_own_retry_instruction() -> None:
    instruction = gate.stricter_instruction(gate.SCORE_OUTSIDE_LEVEL)
    assert "mark range" in instruction
    criterion = CriterionContext(code="C1", title="Market", max_score=25, weight=1, descriptor="x", levels=LEVELS)
    pair = judge_prompt(criterion, [("e1", "text")], attempt=2, previous_failure=gate.SCORE_OUTSIDE_LEVEL)
    assert instruction in pair.user


def test_level_spans_cover_whole_lines() -> None:
    spans = gate.level_spans(BANDED, LEVELS, within=BANDED_SPAN)
    assert [(s.label, s.low, s.high) for s in spans] == [("Weak", 0, 13), ("Good", 14, 20), ("Excellent", 21, 25)]
    assert all(BANDED[s.start : s.end].startswith(s.label) for s in spans)
