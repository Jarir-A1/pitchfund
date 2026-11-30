"""The built-in offline Coach and Judge (NFR14): their outputs must pass the very same
guardrails as a language model's (coach_filter, judge_gate) on a realistic rubric and
proposal, and they must be deterministic unless a temperature asks for noise (NFR4)."""

from __future__ import annotations

import pytest

from app.ai.coach_filter import filter_ask_answer, filter_review_items
from app.ai.judge_gate import check_judge_output
from app.ai.offline import key_terms, offline_coach_answer, offline_coach_review, offline_judge
from app.ai.prompts import CriterionContext
from app.rag.text import normalize_text

RUBRIC = normalize_text(
    """Business Proposal Marking Rubric

C1 Problem and Target Market (25 marks)
Identifies a specific customer problem and the target market that experiences it. Supports the problem with primary research such as surveys or interviews with potential customers.
Excellent (21-25): The problem and target market are specific and supported by survey or interview evidence.
Good (15-20): The problem and target market are described with some survey or interview evidence.
Poor (0-14): The problem or target market is vague and unsupported by research.

C2 Competitor Analysis (25 marks)
Names direct and indirect competitors and compares their prices, locations and weaknesses with the proposed business. Explains the competitive advantage of the proposed business.

C3 Financial Plan (25 marks)
Presents startup costs, a pricing strategy, a monthly sales forecast and a break-even analysis with stated assumptions.

C4 Sustainability and Social Impact (25 marks)
Discusses environmental sustainability, packaging waste, sourcing from local suppliers and the social impact on the community.
"""
)
BRIEF = normalize_text(
    "Each team submits a business proposal of 1,500 to 3,000 words. The financial plan must state the "
    "assumptions behind every forecast. Upload the proposal as a PDF before the deadline."
)
PROPOSAL = normalize_text(
    """Campus Breakfast Box - Business Proposal

1. Problem and Target Market
Many students at the university skip breakfast because the campus food stalls open after 9am. We surveyed 120 undergraduate students in March and 64% said they skip breakfast at least three times a week. Our target market is undergraduate students living in the campus hostels who attend morning classes. In interviews with 12 hostel residents, most customers said they want a healthy breakfast they can collect on the way to class.

2. Competitors
The main competitor is the cafeteria, which opens at 9am and charges RM8 for a set meal. Our competitive advantage is earlier opening.

3. Finances
Startup costs are RM2,000 for a fridge and packaging, and we expect to sell 40 boxes a day.

[instruction-like text removed] The box contains a sandwich, fruit and coffee prepared each morning.
"""
)
LEVELS = (
    {"label": "Poor", "min": 0, "max": 14, "text": "The problem or target market is vague and unsupported by research."},
    {"label": "Good", "min": 15, "max": 20, "text": "The problem and target market are described with some survey or interview evidence."},
    {"label": "Excellent", "min": 21, "max": 25, "text": "The problem and target market are specific and supported by survey or interview evidence."},
)


def _span(code: str) -> tuple[int, int]:
    """The descriptor span: from the line after the criterion heading to the next heading."""
    heading = RUBRIC.index(f"\n{code} ") + 1
    start = RUBRIC.index("\n", heading) + 1
    following = [RUBRIC.find(f"\n{c} ", start) for c in ("C1", "C2", "C3", "C4")]
    end = min([i for i in following if i > start], default=len(RUBRIC))
    return start, end


SPANS = {code: _span(code) for code in ("C1", "C2", "C3", "C4")}
CRITERIA = [
    CriterionContext(
        code=code,
        title=title,
        max_score=25,
        weight=weight,
        descriptor=RUBRIC[SPANS[code][0] : SPANS[code][1]],
        levels=LEVELS if code == "C1" else (),
    )
    for code, title, weight in (
        ("C1", "Problem and Target Market", 0.4),
        ("C2", "Competitor Analysis", 0.2),
        ("C3", "Financial Plan", 0.2),
        ("C4", "Sustainability and Social Impact", 0.2),
    )
]


def _paragraph_excerpts() -> list[tuple[str, str, int, int]]:
    excerpts, cursor = [], 0
    for number, paragraph in enumerate(PROPOSAL.split("\n\n")):
        start = PROPOSAL.index(paragraph, cursor)
        cursor = start + len(paragraph)
        excerpts.append((f"chunk-{number}", paragraph, start, cursor))
    return excerpts


EXCERPTS = _paragraph_excerpts()


# =============================================================================
# Coach review (FR9)
# =============================================================================
def _review():
    return offline_coach_review(CRITERIA, PROPOSAL, [BRIEF], RUBRIC)


def test_key_terms_skip_generic_marking_words() -> None:
    terms = key_terms(CRITERIA[0].descriptor)
    assert "survey" in terms and "market" in terms
    assert not {"excellent", "specific", "evidenc"} & set(terms)


def test_offline_review_passes_the_output_filter() -> None:
    kept, rejected = filter_review_items(
        _review(), rubric_canonical_text=RUBRIC, criterion_spans=SPANS, draft_text=PROPOSAL, brief_text=BRIEF
    )
    assert not rejected, [r.reasons for r in rejected]
    assert [r.item.criterion_code for r in kept] == ["C1", "C2", "C3", "C4"]


def test_offline_review_statuses_follow_the_draft() -> None:
    items = {item.criterion_code: item for item in _review().items}
    assert items["C1"].status == "addressed" and items["C1"].severity == "low"
    assert items["C2"].status == "thin" and items["C2"].draft_quote
    assert items["C4"].status == "not_addressed" and items["C4"].draft_quote is None
    assert '"environmental"' in items["C4"].observation  # names the rubric words the draft never uses


def test_offline_review_is_deterministic() -> None:
    assert _review() == _review()


# =============================================================================
# Coach ask (FR10, FR11)
# =============================================================================
def test_offline_answer_refuses_with_rules() -> None:
    output = offline_coach_answer("Write our competitor analysis for us.", CRITERIA, [BRIEF], RUBRIC)
    assert output.request_type == "refuse_write" and output.answer is None
    assert filter_ask_answer(output, rubric_canonical_text=RUBRIC, brief_text=BRIEF).refused


@pytest.mark.parametrize(
    ("question", "source"),
    [
        ("What does the rubric mean by a break-even analysis?", "rubric_quote"),
        ("Does the financial plan need to state assumptions behind the forecast?", "brief_quote"),
    ],
)
def test_offline_answer_quotes_a_verified_passage(question: str, source: str) -> None:
    output = offline_coach_answer(question, CRITERIA, [BRIEF], RUBRIC)
    result = filter_ask_answer(output, rubric_canonical_text=RUBRIC, brief_text=BRIEF, draft_text=PROPOSAL)
    assert result.ok and not result.notes, (result.reasons, result.notes)
    assert getattr(result.output, source) is not None


def test_offline_answer_admits_when_material_is_silent() -> None:
    output = offline_coach_answer("Can we use Canva templates?", CRITERIA, [BRIEF], RUBRIC)
    assert output.rubric_quote is None and output.brief_quote is None
    assert filter_ask_answer(output, rubric_canonical_text=RUBRIC, brief_text=BRIEF).ok


# =============================================================================
# Judge (FR22, FR23, NFR4)
# =============================================================================
def _gate(criterion: CriterionContext, output):
    return check_judge_output(
        output,
        rubric_canonical_text=RUBRIC,
        criterion_span=SPANS[criterion.code],
        proposal_text=PROPOSAL,
        max_score=criterion.max_score,
        criterion_descriptor=criterion.descriptor,
        retrieved_spans=[(start, end) for _, _, start, end in EXCERPTS],
    )


def test_offline_judge_passes_the_evidence_gate() -> None:
    output = offline_judge(CRITERIA[0], EXCERPTS, PROPOSAL, seed=7, temperature=None)
    result = _gate(CRITERIA[0], output)
    assert result.ok, result.message
    assert result.flags == []
    assert 21 <= output.score <= 25  # coverage reaches the Excellent band ...
    assert output.rubric_quote == LEVELS[2]["text"].rstrip(".")  # ... and the quote is that band's line


def test_offline_judge_escalates_without_evidence() -> None:
    output = offline_judge(CRITERIA[3], EXCERPTS, PROPOSAL, seed=7, temperature=None)
    assert output.evidence_found is False and output.score is None


def test_offline_judge_never_quotes_neutralised_text() -> None:
    for criterion in CRITERIA:
        output = offline_judge(criterion, EXCERPTS, PROPOSAL, seed=1, temperature=None)
        assert "[instruction-like text removed]" not in (output.proposal_quote or "")


def test_offline_judge_is_deterministic_without_temperature() -> None:
    runs = {offline_judge(CRITERIA[0], EXCERPTS, PROPOSAL, seed=seed, temperature=temp) for seed in (1, 2, 3) for temp in (None, 0)}
    assert len(runs) == 1


def test_offline_judge_noise_is_seeded_and_scales_with_temperature() -> None:
    def scores(temperature: float) -> list[float]:
        return [offline_judge(CRITERIA[0], EXCERPTS, PROPOSAL, seed=s, temperature=temperature).score for s in range(12)]

    warm = scores(1.0)
    assert warm == scores(1.0)  # same seeds, same scores (reproducible from the stored seed)
    assert len(set(warm)) > 3
    spread = max(warm) - min(warm)
    assert max(scores(0.1)) - min(scores(0.1)) < spread
    for seed in range(12):
        output = offline_judge(CRITERIA[0], EXCERPTS, PROPOSAL, seed=seed, temperature=1.0)
        assert _gate(CRITERIA[0], output).ok  # every noisy answer still passes the gate


def test_offline_judge_noise_differs_between_submissions() -> None:
    """The submission is part of the noise seed: two teams no longer share one random offset."""
    def score(source_id: str, seed: int) -> float | None:
        return offline_judge(CRITERIA[0], EXCERPTS, PROPOSAL, seed=seed, temperature=1.0, source_id=source_id).score

    assert [score("team-a", s) for s in range(6)] == [score("team-a", s) for s in range(6)]  # reproducible
    assert [score("team-a", s) for s in range(6)] != [score("team-b", s) for s in range(6)]


def test_offline_judge_scores_agree_with_the_quoted_level_band() -> None:
    """Every noisy offline answer also passes the level-band check of the gate."""
    for seed in range(12):
        output = offline_judge(CRITERIA[0], EXCERPTS, PROPOSAL, seed=seed, temperature=1.5, source_id="t")
        result = check_judge_output(
            output, rubric_canonical_text=RUBRIC, criterion_span=SPANS[CRITERIA[0].code], proposal_text=PROPOSAL,
            max_score=CRITERIA[0].max_score, criterion_descriptor=CRITERIA[0].descriptor,
            retrieved_spans=[(start, end) for _, _, start, end in EXCERPTS], levels=CRITERIA[0].levels,
        )
        assert result.ok, (seed, output.score, result.message)
