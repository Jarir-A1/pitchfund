"""Structured outputs of the Pitch Coach, the AI Judge and LLM-assisted rubric parsing.

Every output exists in two forms:

* a Pydantic v2 model - what the application validates and works with;
* a provider-safe JSON schema generated from that model by `strict_schema()` - the
  structured-output contract sent to the model provider.

The schema is the second of the Coach's three guardrail layers (IR 3.7.3: the schema
"can accommodate only a criterion identifier, a severity level, a quotation from the
rubric and a brief observation, leaving no slot for prose for the proposal") and the
shape of the Judge's answer (IR 3.7.4: "There is no room for prose in the assessment").
That is why `additionalProperties` is false everywhere and JudgeOutput has no free-text
field at all.

Why the generated schema looks the way it does ("strict-compatible"): the same schema
must be accepted by OpenAI strict mode, Anthropic structured outputs, Gemini
`response_json_schema` and Groq, so it uses only the subset they all support:
  * every property is listed in `required`; an optional value is nullable, not omitted;
  * nullable scalars use a type union, e.g. {"type": ["string", "null"]};
  * `additionalProperties: false` at every level;
  * no `$ref` / `$defs` - nested models are inlined;
  * no range keywords (minimum, maxLength, minItems, ...) because some providers reject
    them. Ranges are enforced by the Pydantic validators instead, and a score's range
    (which depends on the criterion) by the evidence gate (app/ai/judge_gate.py);
  * only model-facing descriptions: a class docstring is developer documentation, so it
    never reaches the provider (it would cost tokens on every call and say nothing useful).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.ai.base import ProviderOutputError
from app.rag.text import locate_quote

# Frozen: outputs are values. extra="forbid": a key the schema does not define is an
# error, so a provider that ignores the schema cannot smuggle prose in (IR 3.7.3).
# allow_inf_nan=False: Python's json module accepts NaN/Infinity tokens; scores must not.
_STRICT = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

HintStatusValue = Literal["not_addressed", "thin", "addressed"]
SeverityValue = Literal["high", "medium", "low"]
RequestTypeValue = Literal[
    "explain_requirement",
    "clarify_rubric",
    "process_question",
    "refuse_write",
    "refuse_figures",
    "refuse_grade",
    "refuse_compare",
    "refuse_other",
]

# Ask-mode request types the Coach may answer (FR10) and the ones it must refuse (FR11).
ALLOWED_REQUEST_TYPES: tuple[str, ...] = ("explain_requirement", "clarify_rubric", "process_question")
REFUSAL_REQUEST_TYPES: tuple[str, ...] = (
    "refuse_write",
    "refuse_figures",
    "refuse_grade",
    "refuse_compare",
    "refuse_other",
)


def _enum_token(value: Any) -> Any:
    """Accept 'Not addressed' / 'NOT-ADDRESSED' for 'not_addressed'.

    Providers that fall back to plain JSON mode (no schema enforcement) are less exact
    about enum spelling; normalising here avoids a costly retry for a cosmetic slip.
    """
    if isinstance(value, str):
        return re.sub(r"[\s\-]+", "_", value.strip().lower())
    return value


def _blank_to_none(value: Any) -> Any:
    """An empty string in a nullable field means "no value" - store null, not ''."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _no_bool(value: Any) -> Any:
    """Pydantic's lax mode turns `true` into 1.0. A boolean where a number belongs is a
    malformed answer (e.g. `"score": true`), not a score of one mark, so reject it."""
    if isinstance(value, bool):
        raise ValueError("must be a number, not true/false")
    return value


# =============================================================================
# Pitch Coach (IR 3.7.3, FR9-FR11, SPEC 4.8)
# =============================================================================
class CoachItem(BaseModel):
    """One gap flag for one rubric criterion (stored as a coach_hints row)."""

    model_config = _STRICT

    criterion_code: str = Field(description="Exact code of the rubric criterion, e.g. C1.")
    status: HintStatusValue = Field(
        description="not_addressed: nothing in the draft speaks to it; thin: touched but underdeveloped "
        "for its weight; addressed: clearly covered."
    )
    severity: SeverityValue = Field(description="How much the gap matters given the criterion's weight.")
    rubric_quote: str = Field(description="At least 4 consecutive words copied exactly from this criterion's rubric text.")
    observation: str = Field(description="At most 50 words, second person. Describes the gap; never drafts content.")
    question: str = Field(description="One question a marker may ask about this criterion, at most 25 words.")
    draft_quote: str | None = Field(
        description="Words copied exactly from the draft where the criterion is touched, or null."
    )

    @field_validator("status", "severity", mode="before")
    @classmethod
    def _normalise_enum(cls, value: Any) -> Any:
        return _enum_token(value)

    @field_validator("criterion_code", mode="before")
    @classmethod
    def _strip_code(cls, value: Any) -> Any:
        return _strip(value)

    @field_validator("draft_quote", mode="before")
    @classmethod
    def _empty_quote_is_null(cls, value: Any) -> Any:
        return _blank_to_none(value)


class CoachReviewOutput(BaseModel):
    """'Check my draft' (FR9): one item per rubric criterion."""

    model_config = _STRICT

    items: list[CoachItem] = Field(description="One item per rubric criterion, in the order given.")


class CoachAskOutput(BaseModel):
    """'Explain a requirement' (FR10). The model classifies the request itself; a refuse_*
    type means the platform shows the FR28 refusal explanation instead of an answer."""

    model_config = _STRICT

    request_type: RequestTypeValue = Field(description="What the team asked for; refuse_* types are not answered.")
    answer: str | None = Field(
        description="At most 120 words explaining what is required without supplying content, or null when refusing."
    )
    rubric_quote: str | None = Field(description="At least 4 words copied exactly from the rubric, or null.")
    brief_quote: str | None = Field(description="At least 4 words copied exactly from the brief, or null.")

    @field_validator("request_type", mode="before")
    @classmethod
    def _normalise_enum(cls, value: Any) -> Any:
        return _enum_token(value)

    @field_validator("answer", "rubric_quote", "brief_quote", mode="before")
    @classmethod
    def _empty_is_null(cls, value: Any) -> Any:
        return _blank_to_none(value)

    @property
    def is_refusal(self) -> bool:
        return self.request_type in REFUSAL_REQUEST_TYPES


# =============================================================================
# AI Judge (IR 3.7.4, FR22-FR24, SPEC 4.9)
# =============================================================================
class JudgeOutput(BaseModel):
    """The Judge's whole answer for one (submission, criterion) task.

    Deliberately NO prose field: the assessment is a score plus two verbatim quotations
    that the evidence gate can check character for character (IR 3.7.4).
    The score's valid range depends on the criterion (0..max_score), so the gate checks
    it and can ask for a corrected score with a specific retry instruction.
    """

    model_config = _STRICT

    evidence_found: bool = Field(description="false when no excerpt demonstrates the criterion; then all other fields are null.")
    score: float | None = Field(description="A number from 0 to the criterion's maximum score, or null.")
    rubric_quote: str | None = Field(
        description="Copied character for character from this criterion's rubric text: the line naming the level awarded."
    )
    proposal_quote: str | None = Field(
        description="One continuous passage copied character for character from one proposal excerpt."
    )

    @field_validator("score", mode="before")
    @classmethod
    def _score_is_a_number(cls, value: Any) -> Any:
        return _no_bool(_blank_to_none(value))

    @field_validator("rubric_quote", "proposal_quote", mode="before")
    @classmethod
    def _empty_is_null(cls, value: Any) -> Any:
        return _blank_to_none(value)


# =============================================================================
# LLM-assisted rubric parsing (FR4, SPEC 5 POST /campaigns/{id}/rubric/reparse)
# =============================================================================
class ParsedCriterion(BaseModel):
    """One criterion found by the model. The model never rewrites the rubric: it returns
    short verbatim ANCHORS and the platform cuts the original text between them, so the
    canonical rubric text stays the lecturer's own wording."""

    model_config = _STRICT

    code: str = Field(description="The criterion's label as written (e.g. C1, 1, A); C1, C2... if it has none.")
    title: str = Field(description="The criterion's short name as written.")
    max_score: float = Field(description="Maximum marks for the criterion.")
    weight: float | None = Field(description="Weight as a fraction (25% -> 0.25) if the rubric states one, else null.")
    start_anchor: str = Field(description="The first 5 to 12 words of the criterion's block, copied exactly.")
    end_anchor: str = Field(description="The last 5 to 12 words of the criterion's block, copied exactly.")

    @field_validator("code", "title", "start_anchor", "end_anchor", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        return _strip(value)

    @field_validator("code", "title", "start_anchor", "end_anchor")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("must not be empty")
        return value

    @field_validator("max_score", "weight", mode="before")
    @classmethod
    def _numbers_are_numbers(cls, value: Any) -> Any:
        return _no_bool(value)

    @field_validator("max_score")
    @classmethod
    def _positive_max(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0:
            raise ValueError("must be greater than zero")
        return value

    @field_validator("weight")
    @classmethod
    def _non_negative_weight(cls, value: float | None) -> float | None:
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError("must be zero or more")
        return value


class RubricParseOutput(BaseModel):
    """The rubric split into criteria (by verbatim anchors)."""

    model_config = _STRICT

    criteria: list[ParsedCriterion] = Field(description="Every criterion of the rubric, in document order.")

    @model_validator(mode="after")
    def _criteria_present_and_unique(self) -> RubricParseOutput:
        if not self.criteria:
            raise ValueError("the rubric must contain at least one criterion")
        seen: set[str] = set()
        for criterion in self.criteria:
            key = criterion.code.casefold()
            if key in seen:
                raise ValueError(f"criterion code '{criterion.code}' appears more than once")
            seen.add(key)
        return self


@dataclass(frozen=True)
class AnchoredCriterion:
    """A parsed criterion cut out of the lecturer's own text: text == source[char_start:char_end]."""

    code: str
    title: str
    max_score: float
    weight: float | None
    char_start: int
    char_end: int
    text: str


def resolve_rubric_anchors(
    source_text: str, parsed: RubricParseOutput
) -> tuple[list[AnchoredCriterion], list[str]]:
    """Turn the model's anchors into exact blocks of `source_text` (FR4).

    Each criterion's block runs from its start anchor to the end of its end anchor, and
    blocks must appear in document order without overlapping. The model's anchors are
    matched with the same deterministic `locate_quote` as the evidence gate, so a model
    that paraphrased an anchor produces a reported problem, never a silently rewritten
    rubric. Returns (blocks, problems); `problems` is empty when every criterion was found.
    """
    blocks: list[AnchoredCriterion] = []
    problems: list[str] = []
    cursor = 0
    for criterion in parsed.criteria:
        start = locate_quote(source_text, criterion.start_anchor, min_words=2, within=(cursor, len(source_text)))
        if not start.ok or start.match is None:
            problems.append(f"{criterion.code}: the start of this criterion could not be found ({start.message}).")
            continue
        end = locate_quote(source_text, criterion.end_anchor, min_words=2, within=(start.match.start, len(source_text)))
        if not end.ok or end.match is None:
            problems.append(f"{criterion.code}: the end of this criterion could not be found ({end.message}).")
            continue
        char_start, char_end = start.match.start, end.match.end
        blocks.append(
            AnchoredCriterion(
                code=criterion.code,
                title=criterion.title,
                max_score=criterion.max_score,
                weight=criterion.weight,
                char_start=char_start,
                char_end=char_end,
                text=source_text[char_start:char_end],
            )
        )
        cursor = char_end
    return blocks, problems


# =============================================================================
# Provider-safe JSON schema
# =============================================================================
# Only these keywords survive; everything else (title, default, minimum, format, ...)
# is dropped because at least one provider rejects or ignores it.
_KEEP_KEYS = ("type", "description", "enum", "properties", "required", "additionalProperties", "items", "anyOf")
_SCALAR_TYPES = frozenset({"string", "number", "integer", "boolean"})


def _merge_nullable(branches: list[dict[str, Any]]) -> dict[str, Any] | None:
    """[{"type": "string"}, {"type": "null"}] -> {"type": ["string", "null"]} (scalars only)."""
    if len(branches) != 2:
        return None
    nulls = [b for b in branches if b.get("type") == "null"]
    others = [b for b in branches if b.get("type") != "null"]
    if len(nulls) != 1 or len(others) != 1:
        return None
    other = others[0]
    if other.get("type") not in _SCALAR_TYPES:
        return None  # nullable objects/arrays keep anyOf, which every provider supports
    merged = dict(other)
    merged["type"] = [other["type"], "null"]
    if "enum" in merged:
        merged["enum"] = [*merged["enum"], None]
    return merged


def _with_site_description(resolved: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """Attach the description written where a nested model is USED (Field(description=...))."""
    if "description" in node:
        resolved = {**resolved, "description": node["description"]}
        return {key: resolved[key] for key in _KEEP_KEYS if key in resolved}
    return resolved


def _strict_node(node: dict[str, Any], defs: Mapping[str, Any], stack: tuple[str, ...]) -> dict[str, Any]:
    if "$ref" in node:
        name = str(node["$ref"]).rsplit("/", 1)[-1]
        if name in stack:
            raise ValueError(f"'{name}' is recursive; strict schemas cannot inline recursive models")
        return _with_site_description(_strict_node(defs[name], defs, (*stack, name)), node)
    if "allOf" in node and len(node["allOf"]) == 1:  # older Pydantic wraps a described $ref in allOf
        return _with_site_description(_strict_node(node["allOf"][0], defs, stack), node)
    if "anyOf" in node:
        branches = [_strict_node(branch, defs, stack) for branch in node["anyOf"]]
        merged = _merge_nullable(branches) or {"anyOf": branches}
        return _with_site_description(merged, node)

    out: dict[str, Any] = {}
    if "const" in node:  # Literal with one value -> a one-value enum (const is not universal)
        out["enum"] = [node["const"]]
    for key in ("type", "enum"):
        if key in node:
            out[key] = list(node[key]) if key == "enum" else node[key]
    is_object = node.get("type") == "object" or "properties" in node
    if "description" in node and not is_object:
        # An object's own description is its class docstring (developer documentation).
        out["description"] = node["description"]
    if is_object:
        properties = node.get("properties", {})
        if not properties:
            raise ValueError("free-form objects are not allowed in a strict schema; use a model with fields")
        out["type"] = "object"
        out["properties"] = {name: _strict_node(sub, defs, stack) for name, sub in properties.items()}
        out["required"] = list(properties)  # strict mode: every property is required
        out["additionalProperties"] = False
    if node.get("type") == "array":
        out["items"] = _strict_node(node.get("items", {}), defs, stack)
    return {key: out[key] for key in _KEEP_KEYS if key in out}


@lru_cache(maxsize=32)
def _strict_schema_json(model_cls: type[BaseModel]) -> str:
    raw = model_cls.model_json_schema(mode="validation")
    return json.dumps(_strict_node(raw, raw.get("$defs", {}), ()))


def strict_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """Provider-safe JSON schema for a Pydantic model (see the module docstring).

    Returns a fresh dict on every call, so a caller can never modify the cached copy.
    """
    return json.loads(_strict_schema_json(model_cls))


@dataclass(frozen=True)
class OutputSchema:
    """A named structured output: what to send as `schema` / `schema_name` to
    LLMClient.generate_json and which model validates the answer."""

    name: str
    model: type[BaseModel]
    purpose: str

    @property
    def json_schema(self) -> dict[str, Any]:
        return strict_schema(self.model)


COACH_REVIEW = "coach_review"
COACH_ASK = "coach_ask"
JUDGE_SCORE = "judge_score"
RUBRIC_PARSE = "rubric_parse"

# Names follow OpenAI's schema-name rule (^[a-zA-Z0-9_-]{1,64}$), the strictest of the providers.
SCHEMAS: Mapping[str, OutputSchema] = MappingProxyType(
    {
        COACH_REVIEW: OutputSchema(COACH_REVIEW, CoachReviewOutput, "Coach 'check my draft' gap flags (FR9)"),
        COACH_ASK: OutputSchema(COACH_ASK, CoachAskOutput, "Coach answer to one question (FR10, FR11)"),
        JUDGE_SCORE: OutputSchema(JUDGE_SCORE, JudgeOutput, "Judge score with two verbatim quotations (FR22, FR23)"),
        RUBRIC_PARSE: OutputSchema(RUBRIC_PARSE, RubricParseOutput, "Rubric split into criteria by anchors (FR4)"),
    }
)


def schema_for(name: str) -> dict[str, Any]:
    """The provider-safe JSON schema registered under `name`."""
    return SCHEMAS[name].json_schema


# =============================================================================
# Validating a provider's answer
# =============================================================================
ModelT = TypeVar("ModelT", bound=BaseModel)


def describe_validation_error(exc: ValidationError, *, limit: int = 3) -> str:
    """Short, readable summary of what was wrong (used in logs and retry instructions)."""
    problems: list[str] = []
    for error in exc.errors()[:limit]:
        location = ".".join(str(part) for part in error.get("loc", ())) or "answer"
        problems.append(f"{location}: {error.get('msg', 'invalid value')}")
    extra = len(exc.errors()) - limit
    if extra > 0:
        problems.append(f"and {extra} more problem{'s' if extra > 1 else ''}")
    return "The answer did not match the required format (" + "; ".join(problems) + ")."


def parse_output(model_cls: type[ModelT], data: Any) -> ModelT:
    """Validate a provider's JSON object against `model_cls`.

    Raises ProviderOutputError (from app.ai.base), the same error the clients raise for
    malformed JSON, so callers handle "answered, but not in the required shape" in one
    place: retry with a stricter instruction (FR24) or report a failed coach session.
    """
    try:
        return model_cls.model_validate(data)
    except ValidationError as exc:
        raise ProviderOutputError(describe_validation_error(exc)) from exc


__all__ = [
    "ALLOWED_REQUEST_TYPES",
    "COACH_ASK",
    "COACH_REVIEW",
    "JUDGE_SCORE",
    "REFUSAL_REQUEST_TYPES",
    "RUBRIC_PARSE",
    "SCHEMAS",
    "AnchoredCriterion",
    "CoachAskOutput",
    "CoachItem",
    "CoachReviewOutput",
    "JudgeOutput",
    "OutputSchema",
    "ParsedCriterion",
    "RubricParseOutput",
    "describe_validation_error",
    "parse_output",
    "resolve_rubric_anchors",
    "schema_for",
    "strict_schema",
]
