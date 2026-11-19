"""Rubric parsing, canonical text and the quality report (FR4, FR24)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.ai.base import LLMResponse, ProviderUnavailable
from app.rag.rubric_parser import (
    build_canonical,
    parse_level,
    parse_rubric,
    parse_rubric_with_llm,
    rubric_quality_report,
)

FIXTURE = Path(__file__).parent / "fixtures" / "rag" / "rubric.md"


def test_fixture_rubric_parses_into_four_weighted_criteria_with_levels():
    parsed = parse_rubric(FIXTURE.read_text(encoding="utf-8"))
    assert [c.code for c in parsed.criteria] == ["C1", "C2", "C3", "C4"]
    assert [c.title for c in parsed.criteria][:2] == ["Market analysis", "Financial projection"]
    assert all(c.max_score == 25 and c.weight == 0.25 for c in parsed.criteria)
    assert [lv["label"] for lv in parsed.criteria[0].levels] == ["Excellent", "Good", "Weak"]
    assert parsed.criteria[0].levels[0]["min"] == 21 and parsed.criteria[0].levels[0]["max"] == 25
    assert "Total" not in parsed.criteria[-1].descriptor  # the total line ends the last block
    assert parsed.quality == "high" and not parsed.warnings


def test_code_style_with_percentages_and_inline_descriptor():
    parsed = parse_rubric("C1: Problem (20%) - Defines the problem.\nC2: Solution (80%)\nDescribes the solution.")
    assert [(c.code, c.title, c.max_score, c.weight) for c in parsed.criteria] == [
        ("C1", "Problem", 20, 0.2),
        ("C2", "Solution", 80, 0.8),
    ]
    assert parsed.criteria[0].descriptor == "Defines the problem."


def test_table_rows_with_level_columns():
    text = "Criterion | Marks | Excellent (8-10) | Poor (0-4)\nMarket | 10 | Sized market | No sizing\nTeam | 30 | Clear roles | Unclear"
    parsed = parse_rubric(text)
    assert [(c.title, c.max_score, c.weight) for c in parsed.criteria] == [("Market", 10, 0.25), ("Team", 30, 0.75)]
    assert parsed.criteria[0].levels[0] == {"label": "Excellent", "min": 8, "max": 10, "text": "Sized market"}
    assert "Excellent (8-10): Sized market" in parsed.criteria[0].descriptor


def test_markdown_headings_need_marks_or_levels():
    text = "# Rubric\n## Introduction\nRead carefully.\n## Market\nMarks: 30\nGood (5-10): market text\n## Team\nMarks: 10\nWho does what."
    parsed = parse_rubric(text)
    assert [c.title for c in parsed.criteria] == ["Market", "Team"]
    assert parsed.criteria[0].max_score == 30 and "Marks: 30" not in parsed.criteria[0].descriptor


def test_unrecognised_text_reports_low_quality():
    parsed = parse_rubric("Please mark fairly and give feedback.")
    assert parsed.criteria == [] and parsed.quality == "low" and parsed.warnings


def test_level_line_parsing():
    assert parse_level("- Excellent (21-25 marks): Clear evidence.") == {
        "label": "Excellent", "min": 21, "max": 25, "text": "Clear evidence."
    }
    assert parse_level("Market analysis (25 marks)") is None


def test_canonical_text_spans_point_at_each_descriptor():
    criteria = parse_rubric(FIXTURE.read_text(encoding="utf-8")).criteria
    canonical, blocks = build_canonical(criteria)
    assert canonical.startswith("C1 - Market analysis (max 25 points, weight 25%)\n")
    for criterion, block in zip(criteria, blocks, strict=True):
        assert canonical[block["descriptor_start"] : block["descriptor_end"]] == criterion.descriptor
        assert canonical[block["block_start"] :].startswith(f"{criterion.code} - {criterion.title}")
    assert blocks[1]["block_start"] == blocks[0]["descriptor_end"] + 2


def test_canonical_refuses_an_empty_descriptor():
    with pytest.raises(ValueError):
        build_canonical([{"code": "C1", "title": "A", "max_score": 5, "weight": 1, "descriptor": " "}])


def test_quality_report_flags_each_problem():
    criteria = [
        {"code": "C1", "title": "Market", "descriptor": "Too short.", "weight": 0.5, "levels": []},
        {"code": "C2", "title": "market", "descriptor": "word " * 20, "weight": 0.3, "levels": [{"label": "Good"}]},
    ]
    report = rubric_quality_report(criteria)
    kinds = {(issue["code"], issue["kind"]) for issue in report["issues"]}
    assert kinds == {("C1", "short_descriptor"), ("C1", "no_levels"), ("C2", "duplicate_title"), (None, "weights_total")}
    assert report["ok"] is False and report["weights_total"] == 0.8


class FakeClient:
    provider, model, family, supports_temperature = "fake", "fake-1", "fake", True

    def __init__(self, data: dict[str, Any] | None = None, error: Exception | None = None) -> None:
        self.data, self.error = data, error

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        assert "boundary" in kwargs["user"].lower() and kwargs["schema_name"] == "rubric_parse"
        if self.error:
            raise self.error
        return LLMResponse(data=self.data or {}, raw_text="{}", provider="fake", model="fake-1", latency_ms=1)


async def test_llm_parse_cuts_blocks_from_the_lecturers_own_text():
    text = "Marking guide\nA. Pitch quality: is the pitch persuasive and clear for investors?\nB. Evidence: does the team support claims with data and sources?"
    data = {
        "criteria": [
            {"code": "A", "title": "Pitch quality", "max_score": 60, "weight": None,
             "start_anchor": "A. Pitch quality: is the", "end_anchor": "clear for investors?"},
            {"code": "B", "title": "Evidence", "max_score": 40, "weight": None,
             "start_anchor": "B. Evidence: does the team", "end_anchor": "with data and sources?"},
        ]
    }
    parsed = await parse_rubric_with_llm(text, FakeClient(data))
    assert parsed.method == "llm"
    assert [(c.code, c.max_score, c.weight) for c in parsed.criteria] == [("A", 60, 0.6), ("B", 40, 0.4)]
    assert all(text[c.source_start : c.source_end].startswith(c.code) for c in parsed.criteria)


async def test_llm_provider_error_falls_back_to_heuristics():
    parsed = await parse_rubric_with_llm(FIXTURE.read_text(encoding="utf-8"), FakeClient(error=ProviderUnavailable("down")))
    assert parsed.method == "heuristic" and len(parsed.criteria) == 4
    assert "built-in parser" in parsed.warnings[0]
