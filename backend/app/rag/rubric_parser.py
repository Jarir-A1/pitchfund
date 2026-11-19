"""Split an uploaded marking rubric into addressable criteria (FR4, IR 3.7.1).

Why the rubric is parsed at all: the Judge scores ONE criterion at a time and must quote
that criterion's own wording (FR22, FR24). So each criterion needs a code, a title, a
maximum score, a weight, its descriptor text and (if the rubric has them) its level bands.

Two parsers produce the same `ParsedRubric`:

    parse_rubric(text)                    heuristics, instant, works offline (default)
    parse_rubric_with_llm(text, client)   the model returns verbatim ANCHORS only and the
                                          platform cuts the lecturer's own text between
                                          them (app.ai.schemas.resolve_rubric_anchors);
                                          any provider problem falls back to heuristics

Either way the lecturer reviews and edits the result before confirming it (human in the
loop, FR4). Confirming builds the canonical rubric text with `build_canonical`; every
rubric quotation the Judge makes is checked against that text by a database trigger.

Formats the heuristics recognise (after rag.text.normalize_text, so dashes are "-"):

    Criterion 1 - Market analysis (25 marks)      explicit criterion labels
    C2: Financial projection (25%)
    3. Team and operations plan [20 points]       numbered / markdown headings WITH marks
    ## Risk assessment                            headings without marks, if their block
    Marks: 20                                     has a marks line or level bands
    Market analysis | 25 | Identifies ...         table rows (extract.py renders tables
                                                  as "cell | cell")
    Excellent (21-25): Clear, evidenced ...       level bands inside a criterion
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.ai.base import ProviderError
from app.ai.prompts import rubric_parse_prompt
from app.ai.schemas import RUBRIC_PARSE, RubricParseOutput, parse_output, resolve_rubric_anchors, schema_for
from app.rag.text import normalize_text, word_count

DEFAULT_MAX_SCORE = 10.0
MIN_DESCRIPTOR_WORDS = 15
MAX_TITLE_CHARS = 200
MAX_CODE_CHARS = 12

# ----------------------------------------------------------------------------- patterns
_UNIT = r"(?P<unit>%|(?:percent|marks?|points?|pts)\b)"
_MARKS = re.compile(r"(?P<num>\d{1,3}(?:\.\d+)?)\s*" + _UNIT, re.IGNORECASE)
_STRONG_CRITERION = re.compile(
    r"^(?:#{1,6}\s*)?(?:\*\*)?criterion\s+(?P<num>\d{1,2}|[A-Z])(?![A-Za-z])\s*[:.)\-]?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_STRONG_CODE = re.compile(r"^(?:#{1,6}\s*)?(?:\*\*)?(?P<code>[Cc]\d{1,2})\s*[:.)\-]\s*(?P<rest>.+)$")
_NUMBERED = re.compile(r"^(?:\*\*)?(?P<num>\d{1,2})[.)]\s+(?P<rest>[A-Za-z*].*)$")
_MD_HEADING = re.compile(r"^#{1,6}\s+(?:(?P<num>\d{1,2})[.)]?\s+)?(?P<rest>\S.*)$")
_RANGE = r"(?P<lo>\d{1,3}(?:\.\d+)?)\s*(?:-|to)\s*(?P<hi>\d{1,3}(?:\.\d+)?)\s*(?:%|marks?|points?|pts)?"
_LEVEL_LABEL_FIRST = re.compile(
    r"^(?:[-*]\s*)?(?:\*\*)?(?P<label>[A-Za-z][A-Za-z /&+']{0,40}?)(?:\*\*)?\s*[(\[]\s*" + _RANGE + r"\s*[)\]]\s*[:\-]?\s*(?P<text>.*)$",
    re.IGNORECASE,
)
_LEVEL_RANGE_FIRST = re.compile(
    r"^(?:[-*]\s*)?" + _RANGE + r"\s*[(\[]?(?P<label>[A-Za-z][A-Za-z /&+']{0,40}?)[)\]]?\s*[:\-]\s*(?P<text>.+)$",
    re.IGNORECASE,
)
_MARKS_LINE = re.compile(r"^(?:max(?:imum)?\s+)?(?:marks?|points?|score)\s*[:=]\s*(?P<num>\d{1,3}(?:\.\d+)?)", re.IGNORECASE)
_WEIGHT_LINE = re.compile(r"^weight(?:ing)?\s*[:=]\s*(?P<num>\d{1,3}(?:\.\d+)?)\s*%", re.IGNORECASE)
_TOTAL = re.compile(r"^(?:#{1,6}\s*)?(?:\*\*)?(?:total|overall\s+total|grand\s+total|overall\s+mark)\b", re.IGNORECASE)
_MD_TABLE_RULE = re.compile(r"^\|?\s*:?-{2,}")
_PURE_MARKS = re.compile(r"^(?P<num>\d{1,3}(?:\.\d+)?)\s*(?P<unit>%|marks?|points?|pts)?$", re.IGNORECASE)
_HEADER_RANGE = re.compile(r"^(?P<label>[A-Za-z][A-Za-z /&+']{0,40}?)\s*[(\[]\s*" + _RANGE + r"\s*[)\]]$", re.IGNORECASE)

_LEVEL_WORDS = frozenset(
    "excellent outstanding exemplary distinction very good good merit satisfactory adequate fair pass "
    "proficient developing beginning limited weak poor fail unsatisfactory inadequate".split()
)
_TITLE_COLUMNS = frozenset({"criterion", "criteria", "area", "component", "section", "element"})
_MARKS_COLUMNS = frozenset({"marks", "mark", "points", "max", "maximum", "weight", "weighting", "score", "%"})
_DESCRIPTION_COLUMNS = frozenset({"description", "descriptor", "details", "detail", "requirements", "expectations"})


# ----------------------------------------------------------------------------- results
@dataclass
class ParsedCriterion:
    code: str
    title: str
    descriptor: str
    max_score: float
    weight: float
    levels: list[dict[str, Any]] = field(default_factory=list)  # [{label, min, max, text}]
    source_start: int | None = None  # span of the whole block in the uploaded text
    source_end: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "title": self.title,
            "descriptor": self.descriptor,
            "max_score": self.max_score,
            "weight": self.weight,
            "levels": self.levels,
            "source_start": self.source_start,
            "source_end": self.source_end,
        }


@dataclass
class ParsedRubric:
    criteria: list[ParsedCriterion]
    warnings: list[str]
    quality: str  # high (clean parse) | medium (found, check the warnings) | low (little or nothing found)
    method: str = "heuristic"  # heuristic | llm


@dataclass
class _Draft:
    """A criterion while it is being assembled."""

    code: str | None
    title: str
    max_score: float | None
    weight_pct: float | None
    start: int
    end: int
    inline: str = ""
    descriptor: str | None = None
    levels: list[dict[str, Any]] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers
def _lines(text: str) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    pos = 0
    for line in text.split("\n"):
        out.append((pos, pos + len(line), line))
        pos += len(line) + 1
    return out


def _number(value: str) -> float:
    return float(value)


def _strip_md(value: str) -> str:
    return value.replace("**", "").replace("__", "").strip()


def _split_header(rest: str) -> tuple[str, float | None, float | None, str]:
    """'Market analysis (20 marks, 25%) - text' -> ('Market analysis', 20, 25, 'text')."""
    rest = _strip_md(rest)
    matches = list(_MARKS.finditer(rest))
    max_score = weight_pct = None
    if matches:
        for m in matches:
            if m.group("unit").lower() in ("%", "percent"):
                weight_pct = weight_pct if weight_pct is not None else _number(m.group("num"))
            elif max_score is None:
                max_score = _number(m.group("num"))
        title_part = rest[: matches[0].start()]
        tail = rest[matches[-1].end():]
    else:
        title_part, tail = rest, ""
        for separator in (": ", " - "):
            if separator in rest:
                title_part, tail = rest.split(separator, 1)
                break
    title = re.sub(r"(?:\b(?:max(?:imum)?|out\s+of|worth)\s*)$", "", title_part.strip(), flags=re.IGNORECASE)
    title = title.strip(" ([-:,").strip()
    inline = tail.lstrip(" )]-:,;").strip() if matches else tail.strip()
    return title[:MAX_TITLE_CHARS], max_score, weight_pct, inline


def parse_level(line: str) -> dict[str, Any] | None:
    """'Excellent (21-25): text' or '21-25 Excellent: text' -> {label, min, max, text}."""
    stripped = _strip_md(line)
    for pattern in (_LEVEL_LABEL_FIRST, _LEVEL_RANGE_FIRST):
        m = pattern.match(stripped)
        if m is None:
            continue
        label = m.group("label").strip(" -")
        if not label or label.lower().startswith(("criterion", "total")):
            continue
        lo, hi = _number(m.group("lo")), _number(m.group("hi"))
        if lo > hi:
            lo, hi = hi, lo
        return {"label": label[:60], "min": lo, "max": hi, "text": m.group("text").strip()}
    return None


def _clean_code(raw: str | None, position: int) -> str:
    if not raw:
        return f"C{position}"
    raw = raw.strip().upper()
    # "1" -> "C1" (bare numbers read badly in the UI); labels such as "C2" or "A" stay as written.
    return (f"C{raw}" if raw.isdigit() else raw)[:MAX_CODE_CHARS]


def _is_total(title: str) -> bool:
    return bool(_TOTAL.match(title)) or title.strip().lower() in ("total", "overall")


# ----------------------------------------------------------------------------- headers
def _strong_header(line: str) -> tuple[str | None, str] | None:
    """(code, rest) for 'Criterion 1 - ...', 'C1: ...', or a numbered/markdown heading that
    states marks; None otherwise."""
    for pattern, group in ((_STRONG_CRITERION, "num"), (_STRONG_CODE, "code")):
        m = pattern.match(line)
        if m:
            return m.group(group), m.group("rest")
    for pattern in (_NUMBERED, _MD_HEADING):
        m = pattern.match(line)
        if m and _MARKS.search(m.group("rest")) and len(line) <= 160:
            return m.group("num"), m.group("rest")
    return None


def _weak_header(line: str, markdown_only: bool) -> tuple[str | None, str] | None:
    m = _MD_HEADING.match(line)
    if m:
        return m.group("num"), m.group("rest")
    if not markdown_only:
        m = _NUMBERED.match(line)
        if m and len(line) <= 100 and not line.rstrip().endswith("."):
            return m.group("num"), m.group("rest")
    return None


def _blocks(text: str, headers: list[tuple[int, int, int, str | None, str]]) -> list[_Draft]:
    """Turn header lines into drafts whose body runs to the next header or a 'Total' line."""
    lines = _lines(text)
    drafts: list[_Draft] = []
    for n, (line_no, start, end, code, rest) in enumerate(headers):
        stop_line = headers[n + 1][0] if n + 1 < len(headers) else len(lines)
        body_end = end
        for _l_start, l_end, line in lines[line_no + 1 : stop_line]:
            if _TOTAL.match(line.strip()):
                break
            body_end = l_end
        title, max_score, weight_pct, inline = _split_header(rest)
        if not title or _is_total(title):
            continue
        drafts.append(_Draft(code, title, max_score, weight_pct, start, body_end, inline))
    return drafts


def _fill_body(text: str, draft: _Draft, header_end: int) -> None:
    """Descriptor = inline text + the verbatim body; levels and marks lines are read from it."""
    kept: list[str] = []
    for line in text[header_end:draft.end].strip().split("\n"):
        line = line.strip()
        level = parse_level(line)
        if level:
            draft.levels.append(level)
        marks, weight = _MARKS_LINE.match(line), _WEIGHT_LINE.match(line)
        if marks or weight:
            # "Marks: 25" is metadata: it goes into max_score, and the canonical header
            # restates it, so it is not repeated in the descriptor.
            if marks and draft.max_score is None:
                draft.max_score = _number(marks.group("num"))
            if weight and draft.weight_pct is None:
                draft.weight_pct = _number(weight.group("num"))
            continue
        kept.append(line)
    body = "\n".join(kept).strip()
    draft.descriptor = "\n".join(part for part in (draft.inline, body) if part).strip()


def _header_lines(text: str) -> list[tuple[int, int, int, str | None, str]]:
    lines = _lines(text)
    strong = [
        (i, s, e, *found)
        for i, (s, e, line) in enumerate(lines)
        if parse_level(line) is None and (found := _strong_header(line.strip())) is not None
    ]
    if strong:
        return strong
    has_markdown = any(_MD_HEADING.match(line) for _, _, line in lines)
    weak = [
        (i, s, e, *found)
        for i, (s, e, line) in enumerate(lines)
        if parse_level(line) is None and (found := _weak_header(line.strip(), has_markdown)) is not None
    ]
    # A weak heading only counts as a criterion if its block states marks or level bands;
    # otherwise "## Introduction" or a numbered instruction would become a criterion.
    kept = []
    for n, header in enumerate(weak):
        stop = weak[n + 1][1] if n + 1 < len(weak) else len(text)
        block = text[header[2]:stop]
        has_marks = bool(_MARKS.search(header[4])) or any(
            _MARKS_LINE.match(ln.strip()) or _WEIGHT_LINE.match(ln.strip()) or parse_level(ln.strip())
            for ln in block.split("\n")
        )
        if has_marks:
            kept.append(header)
    return kept


# ----------------------------------------------------------------------------- tables
def _cells(line: str) -> list[str] | None:
    if "|" not in line:
        return None
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return cells if len(cells) >= 2 else None


def _column_kind(name: str) -> tuple[str, dict[str, Any] | None]:
    clean = _strip_md(name).strip()
    lowered = clean.lower()
    if m := _HEADER_RANGE.match(clean):
        return "level", {"label": m.group("label").strip(), "min": _number(m.group("lo")), "max": _number(m.group("hi"))}
    first = lowered.split(" ")[0] if lowered else ""
    if first in _TITLE_COLUMNS:
        return "title", None
    if first in _MARKS_COLUMNS or lowered in _MARKS_COLUMNS:
        return "marks", None
    if first in _DESCRIPTION_COLUMNS:
        return "description", None
    if lowered in _LEVEL_WORDS or first in _LEVEL_WORDS:
        return "level", {"label": clean, "min": None, "max": None}
    return "description", None


def _table_drafts(text: str) -> list[_Draft]:
    """Rubric tables: one row per criterion, optional header row naming the columns."""
    drafts: list[_Draft] = []
    columns: list[tuple[str, dict[str, Any] | None]] | None = None
    for line_start, line_end, line in _lines(text):
        cells = _cells(line)
        if cells is None or _MD_TABLE_RULE.match(line.strip()):
            continue
        marks_at = next((i for i, c in enumerate(cells[1:], start=1) if _PURE_MARKS.match(_strip_md(c))), None)
        if marks_at is None:
            columns = [_column_kind(cell) for cell in cells]  # a header row
            continue
        title_raw = _strip_md(cells[0])
        code_match = re.match(r"^(?:criterion\s+)?(?P<code>[Cc]?\d{1,2})[.:)\-]?\s+(?P<title>.+)$", title_raw, re.IGNORECASE)
        code, title = (code_match.group("code"), code_match.group("title")) if code_match else (None, title_raw)
        if not title or _is_total(title):
            continue
        mark = _PURE_MARKS.match(_strip_md(cells[marks_at]))
        assert mark is not None
        is_pct = (mark.group("unit") or "").startswith("%")
        value = _number(mark.group("num"))
        draft = _Draft(code, title[:MAX_TITLE_CHARS], None if is_pct else value, value if is_pct else None, line_start, line_end)
        description: list[str] = []
        level_lines: list[str] = []
        for i, cell in enumerate(cells[1:], start=1):
            if i == marks_at or not cell:
                continue
            kind, level = columns[i] if columns and i < len(columns) else ("description", None)
            if kind == "level" and level is not None:
                band = f" ({_fmt(level['min'])}-{_fmt(level['max'])})" if level["min"] is not None else ""
                draft.levels.append({**level, "text": cell})
                level_lines.append(f"{level['label']}{band}: {cell}")
            elif kind != "marks":
                description.append(cell)
        # The description first, then one line per level, so the Judge can quote a level line.
        draft.descriptor = "\n".join(description + level_lines)
        drafts.append(draft)
    return drafts


# ----------------------------------------------------------------------------- weights
def _fmt(value: float | Decimal | None) -> str:
    if value is None:
        return ""
    return f"{float(value):.2f}".rstrip("0").rstrip(".")


def _round4(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def proportional_weights(max_scores: list[float]) -> list[float]:
    """Weights in proportion to the maximum marks, rounded to 4 dp, summing to exactly 1."""
    total = sum(max_scores)
    if total <= 0:
        return [0.0 for _ in max_scores]
    weights = [_round4(score / total) for score in max_scores]
    if weights:
        weights[-1] = _round4(1 - sum(weights[:-1]))
    return weights


def _assign_weights(drafts: list[_Draft], warnings: list[str]) -> list[float]:
    stated = [d.weight_pct for d in drafts]
    max_scores = [float(d.max_score or 0) for d in drafts]
    if all(w is not None for w in stated):
        total = sum(w for w in stated if w is not None)
        if abs(total - 100) <= 2:
            return proportional_weights([w or 0 for w in stated])
        warnings.append(
            f"The stated weights add up to {_fmt(total)}%, not 100%, so weights were set in proportion to the maximum marks."
        )
    elif any(w is not None for w in stated):
        warnings.append("Only some criteria state a weight, so weights were set in proportion to the maximum marks.")
    return proportional_weights(max_scores)


def _finish(drafts: list[_Draft], warnings: list[str], method: str) -> ParsedRubric:
    if not drafts:
        warnings.append(
            "No criteria were recognised. Add them by hand, or format each one like "
            "'Criterion 1 - Market analysis (25 marks)' and upload again."
        )
        return ParsedRubric([], warnings, "low", method)
    for draft in drafts:
        if draft.max_score is None and draft.weight_pct is not None:
            draft.max_score = draft.weight_pct  # only a percentage given: use it as the marks
        if draft.max_score is None and draft.levels:
            draft.max_score = max(level["max"] or 0 for level in draft.levels) or None
        if draft.max_score is None or draft.max_score <= 0:
            draft.max_score = DEFAULT_MAX_SCORE
            warnings.append(
                f"No maximum mark was found for '{draft.title}'; it was set to {_fmt(DEFAULT_MAX_SCORE)}. Check it."
            )
    weights = _assign_weights(drafts, warnings)
    criteria: list[ParsedCriterion] = []
    used: set[str] = set()
    for position, (draft, weight) in enumerate(zip(drafts, weights, strict=True), start=1):
        code = _clean_code(draft.code, position)
        if code in used:
            code = f"C{position}"
            while code in used:
                code = f"{code}b"
        used.add(code)
        criteria.append(
            ParsedCriterion(
                code=code,
                title=draft.title,
                descriptor=normalize_text(draft.descriptor or ""),
                max_score=float(draft.max_score or DEFAULT_MAX_SCORE),
                weight=weight,
                levels=draft.levels,
                source_start=draft.start,
                source_end=draft.end,
            )
        )
    quality = "high" if len(criteria) >= 2 and not warnings else ("medium" if len(criteria) >= 2 else "low")
    if len(criteria) == 1:
        warnings.append("Only one criterion was recognised. Check that the rubric was split correctly.")
    return ParsedRubric(criteria, warnings, quality, method)


# ----------------------------------------------------------------------------- public API
def parse_rubric(text: str) -> ParsedRubric:
    """Heuristic rubric parser (offline, deterministic). `text` is the normalised text."""
    text = normalize_text(text or "")
    warnings: list[str] = []
    headers = _header_lines(text)
    if headers:
        drafts = _blocks(text, headers)
        header_end = {h[1]: h[2] for h in headers}
        for draft in drafts:
            _fill_body(text, draft, header_end[draft.start])
    else:
        drafts = _table_drafts(text)
    return _finish(drafts, warnings, "heuristic")


async def parse_rubric_with_llm(text: str, client: Any) -> ParsedRubric:
    """LLM-assisted parse (POST /campaigns/{id}/rubric/reparse).

    The model only returns anchors; resolve_rubric_anchors() cuts the blocks out of the
    lecturer's own text, so nothing the model writes ends up in the rubric. Any provider
    error, invalid output or unmatched anchor falls back to the heuristic parser, with a
    warning telling the lecturer which parser produced the criteria."""
    text = normalize_text(text or "")
    try:
        prompt = rubric_parse_prompt(text)
        response = await client.generate_json(
            system=prompt.system,
            user=prompt.user,
            schema=schema_for(RUBRIC_PARSE),
            schema_name=RUBRIC_PARSE,
            max_tokens=4000,
            temperature=0.0 if getattr(client, "supports_temperature", False) else None,
        )
        parsed = parse_output(RubricParseOutput, response.data)
    except ProviderError as exc:
        return _fallback(text, f"The AI rubric parser could not be used ({exc}), so the built-in parser was used.")
    blocks, problems = resolve_rubric_anchors(text, parsed)
    if not blocks:
        return _fallback(text, "The AI rubric parser did not quote the rubric exactly, so the built-in parser was used.")
    warnings = list(problems)
    drafts: list[_Draft] = []
    for block in blocks:
        first_line, _, rest = block.text.partition("\n")
        descriptor = rest if rest.strip() and block.title.casefold() in first_line.casefold() else block.text
        draft = _Draft(
            code=block.code,
            title=block.title[:MAX_TITLE_CHARS],
            max_score=block.max_score,
            weight_pct=block.weight * 100 if block.weight is not None else None,
            start=block.char_start,
            end=block.char_end,
            descriptor=descriptor,
        )
        draft.levels = [level for ln in block.text.split("\n") if (level := parse_level(ln.strip()))]
        drafts.append(draft)
    return _finish(drafts, warnings, "llm")


def _fallback(text: str, warning: str) -> ParsedRubric:
    result = parse_rubric(text)
    result.warnings.insert(0, warning)
    if result.quality == "high":
        result.quality = "medium"
    return result


def _get(item: Any, *names: str) -> Any:
    for name in names:
        if isinstance(item, dict) and name in item:
            return item[name]
        if not isinstance(item, dict) and hasattr(item, name):
            return getattr(item, name)
    raise KeyError(names[0])


def criterion_header(code: str, title: str, max_score: Any, weight: Any) -> str:
    """'C1 - Market analysis (max 25 points, weight 25%)' - the first line of a block."""
    return f"{code} - {title} (max {_fmt(max_score)} points, weight {_fmt(float(weight) * 100)}%)"


def build_canonical(criteria: Iterable[Any]) -> tuple[str, list[dict[str, Any]]]:
    """Rebuild the rubric text from the confirmed criteria (FR4, FR24).

    Format per criterion: '{code} - {title} (max {max} points, weight {pct}%)\\n{descriptor}\\n\\n'.
    Returns (canonical_text, blocks) with blocks = [{code, block_start, descriptor_start,
    descriptor_end}]. canonical_text[descriptor_start:descriptor_end] is the descriptor:
    the ONLY span a Judge rubric quotation for that criterion may come from."""
    parts: list[str] = []
    blocks: list[dict[str, Any]] = []
    cursor = 0
    for item in criteria:
        code = str(_get(item, "code")).strip()
        title = " ".join(normalize_text(str(_get(item, "title"))).split())
        descriptor = normalize_text(str(_get(item, "descriptor", "descriptor_text") or ""))
        if not descriptor:
            raise ValueError(f"criterion {code} has no descriptor")
        header = criterion_header(code, title, _get(item, "max_score"), _get(item, "weight")) + "\n"
        block = f"{header}{descriptor}\n\n"
        descriptor_start = cursor + len(header)
        blocks.append(
            {
                "code": code,
                "block_start": cursor,
                "descriptor_start": descriptor_start,
                "descriptor_end": descriptor_start + len(descriptor),
            }
        )
        parts.append(block)
        cursor += len(block)
    return "".join(parts), blocks


def rubric_quality_report(criteria: Iterable[Any]) -> dict[str, Any]:
    """Problems a lecturer should fix before confirming (shown on the review screen).

    short_descriptor  fewer than 15 words: too little for the Judge to anchor a score to
    no_levels         no level bands: the Judge has no wording to justify a level (FR24)
    weights_total     weights do not add up to 100%
    duplicate_title   two criteria with the same title confuse retrieval and the Judge"""
    items = list(criteria)
    issues: list[dict[str, Any]] = []
    seen: dict[str, str] = {}
    total = 0.0
    for item in items:
        code = str(_get(item, "code"))
        title = str(_get(item, "title")).strip()
        descriptor = str(_get(item, "descriptor", "descriptor_text") or "")
        levels = _get(item, "levels") or []
        total += float(_get(item, "weight"))
        words = word_count(descriptor)
        if words < MIN_DESCRIPTOR_WORDS:
            issues.append(
                {
                    "code": code,
                    "kind": "short_descriptor",
                    "message": f"{code} has only {words} words of description. The AI Judge needs at least "
                    f"{MIN_DESCRIPTOR_WORDS} to know what good work looks like.",
                }
            )
        if not levels:
            issues.append(
                {
                    "code": code,
                    "kind": "no_levels",
                    "message": f"{code} has no level bands (e.g. 'Excellent (21-25): ...'), so scores cannot "
                    "point to the wording of a level.",
                }
            )
        key = title.casefold()
        if key in seen:
            issues.append(
                {"code": code, "kind": "duplicate_title", "message": f"{code} has the same title as {seen[key]}."}
            )
        else:
            seen[key] = code
    if not items:
        issues.append({"code": None, "kind": "no_criteria", "message": "The rubric has no criteria."})
    elif abs(total - 1) > 0.001:
        issues.append(
            {
                "code": None,
                "kind": "weights_total",
                "message": f"The weights add up to {_fmt(total * 100)}%, not 100%.",
            }
        )
    return {
        "criteria_count": len(items),
        "weights_total": round(total, 4),
        "issues": issues,
        "ok": not issues,
    }


__all__ = [
    "ParsedCriterion",
    "ParsedRubric",
    "build_canonical",
    "criterion_header",
    "parse_level",
    "parse_rubric",
    "parse_rubric_with_llm",
    "proportional_weights",
    "rubric_quality_report",
]
