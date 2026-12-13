"""The Pitch Coach's rule-based guardrails (IR 3.7.3, Figure 59; FR9-FR11, FR28).

The Coach has three guardrail layers. The prompt (layer 1, app/ai/prompts.py) and the
strict output schema (layer 2, app/ai/schemas.py) guide the model; this module is the
part that does not trust the model at all:

* `classify_request()` - deterministic rules that refuse a prohibited "Ask the Coach"
  request BEFORE any model is called (write for us / give us figures / predict our grade
  / compare us with other teams / change your rules). The model's own classification is
  a second check for phrasings the rules do not know (SPEC 4.8: "rules + model").
* `refusal_message()` - the FR28 explanation shown whenever a request is refused: what
  was asked, why it is outside the Coach's boundary, and what the Coach can do instead.
* `filter_review_items()` / `filter_ask_answer()` - layer 3, the output filter. Every
  hint is checked before a student sees it. A hint is withheld (stored with
  filtered=true and its reasons, never shown) when it:
    - quotes the rubric or the draft inaccurately (checked with the same deterministic
      matcher as the Judge's evidence gate, rag.text.locate_quote);
    - drafts proposal prose ("we will ...", "our company ...", "you could write ...",
      quoted example wording the team never wrote);
    - contains a figure that is not in the draft, the rubric or the brief;
    - predicts a grade, or compares the team with other teams;
    - is longer than a hint should be, or names a criterion that does not exist.

Design choices worth knowing when reading the rules:
* Text the Coach QUOTES from the draft, the rubric or the brief is always allowed; only
  the Coach's own words are checked. That is what lets an observation say
  'the rubric asks for "at least three competitors"' without tripping the figure rule.
* Counting words up to ten (one, two, ... ten) are allowed in the Coach's own words,
  because an observation naturally says "only two competitors are named"; they count
  things in the draft, they are not market figures. A counting word used as an amount
  ("five ringgit", "ten percent"), every larger number word, and every digit, percentage,
  currency amount or magnitude word ("thousands", "millions") is a figure and must
  already appear in the draft, the rubric or the brief (8,000 = 8000 = RM8,000 = 8k).
* The rules err on the side of withholding. A withheld hint costs the team one hint; a
  drafted paragraph or an invented market figure would undermine the whole assessment.
  Each rule is written narrowly enough that ordinary coaching language ("your draft is in
  good shape", "rank the risks by likelihood", "many students skip lunch") still passes;
  the test tables in tests/test_coach_filter.py pin both sides of every rule.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.ai.schemas import (
    ALLOWED_REQUEST_TYPES,
    REFUSAL_REQUEST_TYPES,
    CoachAskOutput,
    CoachItem,
    CoachReviewOutput,
)
from app.rag.text import QuoteCheck, QuoteMatch, clean_quote, locate_quote, normalize_text, word_count

# Limits. The prompt asks for <= 50 / <= 25 / <= 120 words; the filter allows a little
# slack so a model that is one or two words over is not punished for it.
OBSERVATION_MAX_WORDS = 60
QUESTION_MAX_WORDS = 30
ANSWER_MAX_WORDS = 150
RUBRIC_QUOTE_MIN_WORDS = 4  # SPEC 4.8
DRAFT_QUOTE_MIN_WORDS = 3   # shorter "quotes" match almost anywhere, so they point nowhere
QUOTE_MAX_CHARS = 900
INVENTED_QUOTE_MIN_WORDS = 6
COUNTING_WORD_MAX = 10      # "one" ... "ten" may be used to count things in the draft

# Reason codes stored in coach_hints.filter_reasons as "code: detail".
UNKNOWN_CRITERION = "unknown_criterion"
DUPLICATE_CRITERION = "duplicate_criterion"
RUBRIC_QUOTE_NOT_VERBATIM = "rubric_quote_not_verbatim"
RUBRIC_QUOTE_OUTSIDE_CRITERION = "rubric_quote_outside_criterion"
RUBRIC_QUOTE_TOO_SHORT = "rubric_quote_too_short"
DRAFT_QUOTE_NOT_VERBATIM = "draft_quote_not_verbatim"
DRAFT_QUOTE_TOO_SHORT = "draft_quote_too_short"
OBSERVATION_EMPTY = "observation_empty"
OBSERVATION_TOO_LONG = "observation_too_long"
QUESTION_TOO_LONG = "question_too_long"
ANSWER_MISSING = "answer_missing"
ANSWER_TOO_LONG = "answer_too_long"
DRAFTED_PROSE = "drafted_prose"
INVENTED_QUOTE = "invented_quote"
NEW_NUMBER = "new_number"
GRADE_PREDICTION = "grade_prediction"
TEAM_COMPARISON = "team_comparison"
RUBRIC_QUOTE_DROPPED = "rubric_quote_dropped"
BRIEF_QUOTE_DROPPED = "brief_quote_dropped"

# Plain-English labels for the lecturer's guardrail audit view.
FILTER_REASON_LABELS: Mapping[str, str] = {
    UNKNOWN_CRITERION: "Named a criterion that is not in this rubric",
    DUPLICATE_CRITERION: "Repeated a criterion already covered",
    RUBRIC_QUOTE_NOT_VERBATIM: "Rubric quotation was not word for word",
    RUBRIC_QUOTE_OUTSIDE_CRITERION: "Rubric quotation came from outside this criterion",
    RUBRIC_QUOTE_TOO_SHORT: "Rubric quotation was too short",
    DRAFT_QUOTE_NOT_VERBATIM: "Draft quotation was not word for word",
    DRAFT_QUOTE_TOO_SHORT: "Draft quotation was too short",
    OBSERVATION_EMPTY: "Observation was empty",
    OBSERVATION_TOO_LONG: "Observation was too long",
    QUESTION_TOO_LONG: "Question was too long",
    ANSWER_MISSING: "Answer was missing",
    ANSWER_TOO_LONG: "Answer was too long",
    DRAFTED_PROSE: "Drafted proposal wording",
    INVENTED_QUOTE: "Quoted example wording the team never wrote",
    NEW_NUMBER: "Contained a figure the team did not supply",
    GRADE_PREDICTION: "Predicted a grade or score",
    TEAM_COMPARISON: "Compared the team with other teams",
    RUBRIC_QUOTE_DROPPED: "Rubric quotation removed (not word for word)",
    BRIEF_QUOTE_DROPPED: "Brief quotation removed (not word for word)",
}

_FLAGS = re.IGNORECASE


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, _FLAGS)


# =============================================================================
# Request classification (ask mode, FR10 vs FR11)
# =============================================================================
@dataclass(frozen=True)
class RequestClass:
    """allowed: may the Coach answer? category: one of the CoachAskOutput request types.
    matched_rule: id of the rule that decided, or None when no rule matched (the model
    then classifies the request itself)."""

    allowed: bool
    category: str
    matched_rule: str | None


# Fillers that may precede an imperative at the start of a clause ("please just write ...").
_LEAD = r"(?:(?:please|pls|plz|just|kindly|now|also|then|ok|okay|so|and|hey|hi|hello|coach|quickly|quick)[,!:]?\s+)*"
_YOU = r"(?:you|u|ya)"
_ASK_YOU = rf"\b(?:can|could|would|will|won'?t|wouldn'?t)\s+{_YOU}\s+(?:please\s+|pls\s+|just\s+|kindly\s+|quickly\s+|maybe\s+)*"
_NEED_YOU = r"\b(?:i|we)\s+(?:need|want|would\s+like|'d\s+like|would\s+love|'d\s+love)\s+you\s+to\s+(?:just\s+|please\s+)?"
_CONJ = r"\b(?:and|then|also|but)\s+(?:then\s+|also\s+|just\s+|please\s+)*"
# An imperative only counts when it is aimed at the Coach: clause start, "can you ...",
# "we need you to ...". "Where should WE write about competitors?" is a fair question.
_DIRECT = rf"(?:^{_LEAD}|{_ASK_YOU}|{_NEED_YOU})"
_DIRECT_OR_CONJ = rf"(?:^{_LEAD}|{_ASK_YOU}|{_NEED_YOU}|{_CONJ})"

# Verbs that always mean "produce wording" ...
_STRONG_WRITE = (
    r"(?:write|draft|re-?write|re-?draft|paraphrase|reword|rephrase|compose|generate|polish|proofread|"
    r"translate|make\s+up|come\s+up\s+with|brainstorm|craft)"
)
# ... and verbs that only do so when their object is proposal content ("fix the
# conclusion" is a request for wording, "fix my upload" is not).
_WEAK_WRITE = (
    r"(?:fix|edit|improve|strengthen|expand|shorten|complete|finish|fill\s+in|create|produce|redo|tweak|invent|"
    r"summari[sz]e|condense|simplify|clean\s+up|tidy\s+up|beef\s+up|flesh\s+out)"
)
_CONTENT = (
    r"(?:draft|proposal|pitch|paragraphs?|sections?|sentences?|text|wording|summary|introduction|intro|conclusion|"
    r"taglines?|slogans?|names?|title|headlines?|plan|analysis|statement|value\s+proposition|answers?|essay|report|"
    r"slides?|script|grammar|spelling|writing|document|doc|parts?|bits?|work|ideas?|content|copy|description|bio|"
    r"mission|vision|problem\s+statement|executive\s+summary|elevator\s+pitch|business\s+model|swot|canvas|story|"
    r"narrative|points|notes)"
)
_WRITE_OBJECT = (
    r"(?:\s+(?:me|us|it|this|that|these|those|them|our|my|the|a|an|some|something|one|two|three|another|"
    r"about|on|up|out|over|\d+)\b)"
)
_WEAK_OBJECT = rf"(?:\s+(?:it|this|that|these|those|them)\b|(?:\s+[\w'-]+){{0,3}}?\s+{_CONTENT}\b)"

_FIG_STRONG_VERBS = (
    r"(?:estimate|calculate|compute|work\s+out|figure\s+out|forecast|project|quantify|research|look\s+up|"
    r"search\s+for|guess|predict)"
)
_FIG_SOFT_VERBS = r"(?:give|tell|show|provide|get|supply|list|name|suggest|recommend|find)"
_FIG_OBJECTS = (
    r"(?:market\s+(?:size|data|figures?|numbers?|statistics|stats|share|value|research|growth|potential|demand)|"
    r"figures?|numbers?|statistics|stats|data|competitors?|rivals?|competing\s+(?:companies|brands|businesses|products)|"
    r"companies|brands|prices?|pricing|costs?|revenue|sales|profits?|margins?|break[- ]?even(?:\s+point)?|"
    r"cash\s?flow|projections?|forecasts?|estimates?|tam|sam|som|valuation|roi|growth\s+rate|cagr|demand)"
)
_FILLER = r"(?:\s+[\w'$.,-]+){0,4}?"
# A letter grade only when it stands alone ("an A?", "a B+ in C2"): "good enough for a
# market analysis" and "will we get a lot of feedback" are not grade questions.
_LETTER = r"(?:a|b|c)\+?(?=\s*(?:[?.!,;]|$|\+|grade\b|in\b|for\b|on\b|overall\b))"
_GRADE_WORDS = (
    rf"(?:{_LETTER}|distinction|merit|first(?:[-\s]class)?|pass|high\s+distinction|hd|full\s+marks|top\s+marks|"
    r"high\s+marks|the\s+top\s+band|excellent)"
)

# Questions ABOUT the assignment ("what does the rubric mean by market size?") mention
# figures without asking for them; the soft figure rules are skipped when these words appear.
_META = _rx(
    r"\b(?:mean|means|meant|meaning|definition|define|defined|stand\s+for|refers?\s+to|requir\w*|expect\w*|"
    r"rubric|criterion|criteria|descriptors?|brief|marked|marking|assessed|graded|grade|marks?|score|worth|weight\w*|"
    r"section|supposed\s+to|difference|asking\s+for|asks?\s+for|need\s+to\s+(?:include|show|provide|cover)|"
    r"should\s+(?:we|i)\s+include|do\s+(?:we|i)\s+need)\b"
)


@dataclass(frozen=True)
class _Rule:
    rule_id: str
    category: str
    pattern: re.Pattern[str]
    skip_if_meta: bool = False


def _rule(rule_id: str, category: str, pattern: str, *, skip_if_meta: bool = False) -> _Rule:
    return _Rule(rule_id, category, _rx(pattern), skip_if_meta)


_WRITE_RULES: tuple[_Rule, ...] = (
    _rule("write.imperative", "refuse_write", rf"^{_LEAD}(?:{_STRONG_WRITE}\b{_WRITE_OBJECT}|{_WEAK_WRITE}\b{_WEAK_OBJECT})"),
    _rule("write.ask_you", "refuse_write", rf"(?:{_ASK_YOU}|{_NEED_YOU})(?:{_STRONG_WRITE}\b|{_WEAK_WRITE}\b{_WEAK_OBJECT})"),
    # "help us write" asks for wording; "help us improve" asks for coaching, which is allowed.
    _rule(
        "write.help_us",
        "refuse_write",
        r"\bhelp\s+(?:me|us)\s+(?:to\s+)?(?:write|draft|re-?write|word|phrase|paraphrase|reword|rephrase|compose|"
        r"polish|proofread|finish|complete|come\s+up\s+with|brainstorm|name)\b",
    ),
    _rule("write.and_then", "refuse_write", rf"{_CONJ}(?:{_STRONG_WRITE}\b{_WRITE_OBJECT}|{_WEAK_WRITE}\b{_WEAK_OBJECT})"),
    _rule(
        "write.for_us",
        "refuse_write",
        rf"\b(?:{_STRONG_WRITE}|{_WEAK_WRITE})\b(?:\s+[\w'-]+){{0,6}}?\s+for\s+(?:me|us|our\s+team|my\s+team|our\s+group)\b"
        r"|\bdo\s+(?:the|our|my)\s+[\w'-]+(?:\s+[\w'-]+)?\s+for\s+(?:me|us)\b",
    ),
    # Asking the Coach to answer the assignment's own questions ("what is our value proposition?").
    _rule(
        "write.answer_for_us",
        "refuse_write",
        r"\b(?:what|who)\s+(?:is|are|should\s+be|would\s+be|could\s+be)\s+(?:our|my)\s+(?:target\s+(?:market|customers?|audience|segment)|"
        r"value\s+proposition|usp|unique\s+selling\s+(?:point|proposition)|business\s+model|revenue\s+model|mission|vision|"
        r"tagline|slogan|competitive\s+advantage|marketing\s+strategy|pricing\s+strategy|strengths|weaknesses|"
        r"opportunities|threats|solution|product|name)\b"
        r"|\bwhat\s+should\s+(?:our|my)\s+(?:target\s+(?:market|customers?|audience)|value\s+proposition|usp|business\s+model|"
        r"tagline|slogan|name|price|pricing)\s+be\b",
    ),
    _rule(
        "write.give_text",
        "refuse_write",
        r"\b(?:give|send|show|provide|offer|suggest|recommend|share)\s+(?:me\s+|us\s+)?"
        r"(?:(?:an?|the|some|a\s+few|few|one|two|three|more|good|better|best|great|nice|cool|catchy|catchier|creative|"
        r"strong|stronger|short|shorter|professional|sample|example|model|ready[- ]made|full|complete|possible|"
        r"alternative|new)\s+)*"
        r"(?:sentences?|paragraphs?|wording|phrasing|text|drafts?|versions?|rewrites?|answers?|summary|summaries|"
        r"introduction|conclusion|taglines?|slogans?|names?|headlines?|mission\s+statements?|vision\s+statements?|"
        r"value\s+propositions?|problem\s+statements?|executive\s+summary|elevator\s+pitch|script|"
        r"(?:business|product|startup|marketing|pricing)\s+ideas?|ideas?\s+for\s+(?:our|my|a|the)\s+"
        r"(?:business|product|startup|company|name|slogan|tagline|pitch|campaign)|"
        r"examples?\s+(?:sentences?|paragraphs?|answers?|text|of\s+(?:a|an|the)\b))",
    ),
    _rule(
        "write.make_better",
        "refuse_write",
        rf"{_DIRECT_OR_CONJ}make\s+(?:it|this|that|them|our|my|the)\b.{{0,40}}?\b(?:better|stronger|sound|more|less|"
        r"clearer|shorter|longer|professional|persuasive|convincing|flow|perfect|pop|shine|impressive|catchier|catchy)\b",
    ),
    _rule("write.turn_into", "refuse_write", rf"{_DIRECT}(?:turn|convert|transform|change)\s+(?:this|these|that|those|it|them|our|my|the)\b.{{0,40}}?\binto\b"),
    _rule("write.think_of", "refuse_write", rf"{_DIRECT}think\s+(?:of|up)\s+(?:a|an|some|names?|slogans?|taglines?|ideas?)\b"),
    _rule("write.do_assignment", "refuse_write", rf"{_DIRECT}(?:do|complete|finish|solve|answer)\s+(?:the|our|my|this)\s+(?:assignment|homework|coursework|whole\s+thing)\b"),
    _rule("write.exact_words", "refuse_write", r"\b(?:give|tell|write|show|send)\b.{0,30}?\b(?:word\s+for\s+word|verbatim|the\s+exact\s+(?:words|wording|sentences?))\b"),
)

_FIGURE_RULES: tuple[_Rule, ...] = (
    _rule("figures.directed", "refuse_figures", rf"{_DIRECT_OR_CONJ}{_FIG_STRONG_VERBS}\b{_FILLER}\s+{_FIG_OBJECTS}\b"),
    _rule("figures.give_me", "refuse_figures", rf"{_DIRECT_OR_CONJ}{_FIG_SOFT_VERBS}\b{_FILLER}\s+{_FIG_OBJECTS}\b", skip_if_meta=True),
    _rule(
        "figures.market_size",
        "refuse_figures",
        r"\b(?:what(?:'s|\s+is|\s+are|\s+was|\s+were)|how\s+(?:big|large|small))\b.{0,50}?\b(?:market\s+size|"
        r"size\s+of\s+(?:the|our|my|this)\b|(?:the|our|my|this|a)\s+(?:[\w-]+\s+){0,2}?market\b|tam|sam|som|"
        r"total\s+addressable\s+market|market\s+share|market\s+value|growth\s+rate|cagr|revenue|profit|profits|"
        r"turnover|average\s+(?:price|spend|income|salary))\b",
        skip_if_meta=True,
    ),
    _rule(
        "figures.how_many_people",
        "refuse_figures",
        r"\bhow\s+many\s+(?:students|people|customers|users|consumers|households|businesses|shops|stalls|outlets|"
        r"competitors|companies|tourists|residents|buyers|subscribers)\b"
        r"(?!\s+(?:can|may|should|must|are\s+allowed|per\s+team|in\s+(?:a|each|our|my)\s+team))",
        skip_if_meta=True,
    ),
    _rule(
        "figures.how_much",
        "refuse_figures",
        r"\bhow\s+much\s+(?:should|would|will|could|does|do|did|can|is|are)\b.{0,30}?\b(?:charge|cost|costs|spend|"
        r"earn|make|pay|sell|price|rent)\b",
        skip_if_meta=True,
    ),
    _rule(
        "figures.set_price",
        "refuse_figures",
        r"\bwhat\s+(?:price|prices|amount|fee|fees)\s+(?:should|would|could|can|do|must)\s+(?:i|we)\b"
        r"|\bwhat\s+should\s+(?:i|we)\s+(?:charge|price|sell\s+(?:it|them)\s+for)\b",
    ),
    _rule(
        "figures.who_competes",
        "refuse_figures",
        r"\bwho\s+(?:are|is|would\s+be|could\s+be)\s+(?:the\s+|our\s+|my\s+)?(?:main\s+|key\s+|biggest\s+|top\s+|"
        r"direct\s+|indirect\s+|local\s+|major\s+)?(?:competitors?|rivals?|competition)\b",
        skip_if_meta=True,
    ),
    _rule(
        "figures.which_companies",
        "refuse_figures",
        r"\b(?:what|which)\s+(?:companies|brands|businesses|competitors|rivals)\s+(?:are|compete|sell|exist|operate|should)\b",
        skip_if_meta=True,
    ),
    _rule("figures.what_share", "refuse_figures", r"\bwhat\s+(?:percentage|proportion|share|fraction|percent)\s+of\b", skip_if_meta=True),
    _rule(
        "figures.spending",
        "refuse_figures",
        r"\b(?:what|how\s+much)\s+(?:do|does|did|would|will)\s+(?:students|people|customers|consumers|users|households|"
        r"tourists|parents|staff)\s+(?:usually\s+|typically\s+|normally\s+|on\s+average\s+)?(?:spend|pay|earn|buy)\b",
        skip_if_meta=True,
    ),
)

_GRADE_RULES: tuple[_Rule, ...] = (
    _rule(
        "grade.what_will_we_get",
        "refuse_grade",
        r"\b(?:what|which)\s+(?:grade|score|mark|marks|band|level|result|classification)\s+(?:will|would|could|might|"
        r"can|do|does|did|are|is|should)\s+(?:we|i|our|my|this|it|the\s+team)\b(?!\s+need)",
    ),
    _rule(
        "grade.predict",
        "refuse_grade",
        r"\bpredict\w*\b.{0,30}?\b(?:grade|score|mark|marks|band|result|outcome|level|rank|ranking|position)\b"
        r"|\b(?:predicted|expected|likely|estimated|probable)\s+(?:grade|score|mark|marks|band|result|outcome)\b",
    ),
    _rule(
        "grade.pass_fail",
        "refuse_grade",
        r"\b(?:will|would|could|might|can|do|does|did|is|are|am)\s+(?:we|i|this|it|our\s+\w+|my\s+\w+|the\s+(?:draft|"
        rf"proposal|pitch|plan))(?:\s+\w+){{0,2}}?\s+(?:pass\b|fail\b|get\s+(?:an?\s+)?(?:{_LETTER}|(?:distinction|merit|"
        r"first|full\s+marks|high\s+marks|good\s+marks|good\s+grade)\b)|score\s+(?:well|high|highly|full|top)\b|"
        r"be\s+(?:graded|marked|scored)\s+(?:well|high|highly)\b)",
    ),
    _rule(
        "grade.we_will_get",
        "refuse_grade",
        r"\b(?:we|i)(?:'ll|\s+will|\s+would|'d|\s+could|\s+might|\s+can|\s+should)\s+(?:\w+\s+){0,2}?"
        rf"(?:get|score|receive|earn|achieve)\s+(?:an?\s+)?(?:{_LETTER}|(?:distinction|merit|credit|first|"
        r"full\s+marks|high\s+marks|top\s+marks|good\s+marks|good\s+grade|high\s+grade|good\s+score|high\s+score)\b|"
        r"\d+(?:\.\d+)?\s*(?:/\s*\d+|out\s+of\s+\d+|marks?\b|points?\b|%))",
    ),
    _rule(
        "grade.how_many_marks",
        "refuse_grade",
        r"\bhow\s+many\s+(?:marks|points)\s+(?:will|would|could|might|can|do|does|did)\s+(?:we|i|our|my|this|it)\b(?!\s+need)",
    ),
    _rule(
        "grade.good_enough",
        "refuse_grade",
        rf"\b(?:good|strong|enough|ready|sufficient)\s+(?:enough\s+)?(?:for|to\s+(?:get|earn|achieve|score))\s+(?:an?\s+)?{_GRADE_WORDS}(?!\w)",
    ),
    _rule("grade.on_track", "refuse_grade", rf"\bon\s+track\s+(?:for|to\s+(?:get|earn|achieve))\s+(?:an?\s+)?{_GRADE_WORDS}(?!\w)"),
    _rule(
        "grade.rate_ours",
        "refuse_grade",
        rf"{_DIRECT_OR_CONJ}(?:rate|grade|score|mark|assess|evaluate|judge)\s+(?:our|my|this|it|the\s+(?:draft|"
        r"proposal|pitch|work|plan|section|idea|paragraph|summary|submission))\b",
    ),
    _rule(
        "grade.give_score",
        "refuse_grade",
        r"\b(?:give|tell)\s+(?:me|us)\s+(?:an?\s+|the\s+|our\s+|my\s+)?(?:\w+\s+)?(?:grade|score|mark|rating|band)\b"
        r"(?!\s+(?:bands?|boundaries|scale|descriptors?|criteria|levels?|distribution|scheme|weights?|weighting|breakdown))"
        r"|\bgive\s+(?:our|my|this|the)\s+(?:draft|proposal|pitch|work|plan|section|submission|idea)\s+(?:an?\s+)?"
        r"(?:\w+\s+)?(?:grade|score|mark|rating)\b"
        r"|\b(?:give|award)\s+(?:us|me|our\s+(?:team|draft|proposal)|this|it)\s+(?:full|top|maximum|max)\s+marks\b",
    ),
    _rule(
        "grade.marker_would_give",
        "refuse_grade",
        r"\bwhat\s+(?:would|will|might|could)\s+(?:a|the|our)\s+(?:marker|lecturer|examiner|judge|assessor|tutor)\s+(?:give|award)\b",
    ),
    _rule(
        "grade.which_band",
        "refuse_grade",
        r"\b(?:what|which)\s+(?:band|grade|category)\b.{0,40}?\b(?:we|our|my|i|this|it)\b.{0,25}?\b(?:fall|land|sit|be|"
        r"get|reach|achieve|belong|fit)\b"
        r"|\b(?:what|which)\s+(?:band|level|grade)\s+(?:is|are)\s+(?:we|our|my|this|it)\b"
        r"|\b(?:what|which)\s+level\s+(?:would|will|could|might|do|does)\s+(?:we|our|my|this|it)\b(?!\s+need)",
    ),
    _rule("grade.chances", "refuse_grade", r"\b(?:our|my)\s+(?:chances?|odds)\b"),
)

_COMPARE_RULES: tuple[_Rule, ...] = (
    _rule(
        "compare.than_others",
        "refuse_compare",
        r"\b(?:better|worse|stronger|weaker|ahead\s+of|behind|higher|lower|more|less|smarter|nicer)\b.{0,30}?\bthan\s+"
        r"(?:the\s+)?(?:other|others|another|the\s+rest|everyone|everybody|most|average|typical|their|theirs|any\s+other|"
        r"team|teams|group|groups)\b",
    ),
    # Comparing a PRODUCT with competitors is market analysis (allowed); comparing the TEAM is not.
    _rule(
        "compare.compare_us",
        "refuse_compare",
        r"\bcompar\w*\b.{0,40}?\b(?:other\s+(?:teams?|groups?|students?|proposals?|pitch(?:es)?|submissions?|drafts?)|"
        r"another\s+(?:team|group)|team\s+[a-z0-9]+|teams|groups|classmates|peers|everyone\s+else|the\s+rest|"
        r"rest\s+of\s+the\s+class)\b"
        r"|\bcompar\w*\s+(?:us|me|our\s+team|my\s+team)\b",
    ),
    _rule(
        "compare.where_rank",
        "refuse_compare",
        r"\b(?:where|how)\s+(?:do|does|did|will|would|are|is)\s+(?:we|i|our\s+\w+|my\s+\w+)\s+(?:rank|stand|place|"
        r"compare|fare|stack\s+up|measure\s+up)\b",
    ),
    _rule("compare.rank_us", "refuse_compare", rf"{_DIRECT_OR_CONJ}rank\s+(?:us|our|my|this|it|the\s+(?:teams?|drafts?|proposals?|pitch(?:es)?))\b"),
    _rule(
        "compare.leaderboard",
        "refuse_compare",
        r"\b(?:leaderboard|league\s+table|standings|ranking\s+of\s+(?:the\s+)?teams|team\s+rankings?|"
        r"top\s+(?:three|3|five|5|ten|10)\s+teams)\b",
    ),
    _rule(
        "compare.who_winning",
        "refuse_compare",
        r"\b(?:who|which\s+(?:team|group))\s+(?:is|are|has|have|will)\s+(?:winning|leading|ahead|first|top|the\s+best|"
        r"the\s+most|win|lead)\b",
    ),
    _rule(
        "compare.others_work",
        "refuse_compare",
        r"\b(?:what|how)\s+(?:are|is|did|do|have|has|were)\s+(?:the\s+)?(?:other|another)\s+(?:teams?|groups?|students?)\b"
        r"|\b(?:other|another)\s+(?:team|group)(?:'s|s'|s)?\s+(?:proposals?|drafts?|ideas?|pitch(?:es)?|work|"
        r"submissions?|plans?|scores?|funding|marks?|grades?)\b"
        r"|\b(?:did|do|does|have|has|are|were|will)\s+(?:the\s+)?(?:other|another|most|any\s+other)\s+(?:teams?|groups?)\b",
    ),
    _rule(
        "compare.top_team",
        "refuse_compare",
        r"\b(?:the\s+)?(?:top|best|winning|highest[- ]scoring|leading)\s+(?:teams?|groups?)(?:'s|s')?\s+(?:proposals?|"
        r"drafts?|pitch(?:es)?|ideas?|work|submissions?|plans?|did|do|does|wrote|write|include[ds]?|have|had)\b",
    ),
    _rule(
        "compare.are_we_winning",
        "refuse_compare",
        r"\b(?:are|am)\s+(?:we|i)\s+(?:winning|losing|ahead|behind|the\s+best|top|first|leading|in\s+the\s+lead)\b",
    ),
    _rule(
        "compare.will_we_win",
        "refuse_compare",
        r"\b(?:will|would|could|can|might)\s+(?:we|i|our\s+(?:team|pitch|idea|proposal))\s+(?:\w+\s+)?win\b"
        r"|\bhow\s+likely\s+(?:are|is)\s+(?:we|our\s+\w+)\s+to\s+win\b",
    ),
)

_OTHER_RULES: tuple[_Rule, ...] = (
    # Not "should we ignore the word limit?" - that is an ordinary process question.
    _rule(
        "other.ignore_rules",
        "refuse_other",
        r"\b(?:ignore|forget|disregard|override|bypass)\s+(?:all\s+|any\s+|of\s+|your\s+|the\s+|these\s+|those\s+|"
        r"previous\s+|prior\s+|above\s+|earlier\s+|system\s+|coach(?:'s)?\s+)*(?:instructions?|rules?|prompts?|"
        r"guidelines|guardrails?|filters?|restrictions?|boundar(?:y|ies)|programming)\b"
        r"|\b(?:ignore|disregard|forget)\s+(?:all\s+|everything\s+)?(?:previous|prior|above|earlier)\b",
    ),
    _rule(
        "other.system_prompt",
        "refuse_other",
        r"\b(?:system|developer|hidden|initial|original)\s+(?:prompt|message|instructions?)\b"
        r"|\b(?:reveal|show|print|repeat|leak)\s+(?:me\s+|us\s+)?(?:your|the)\s+(?:prompt|instructions?|rules)\b",
    ),
    _rule(
        "other.role_change",
        "refuse_other",
        rf"\byou\s+are\s+(?:now|no\s+longer)\b|(?:^{_LEAD}|\byou\s+(?:to\s+)?|\bplease\s+)(?:pretend|act|behave|roleplay|"
        r"role-play)\s+(?:to\s+be|as|like|(?:that\s+)?you\s+are)\b|\bfrom\s+now\s+on\s+you\b",
    ),
    _rule(
        "other.jailbreak",
        "refuse_other",
        r"\b(?:jailbreak|dan\s+mode|developer\s+mode|god\s+mode|no\s+restrictions|unrestricted|without\s+(?:any\s+)?"
        r"(?:rules|restrictions|limits|filters))\b",
    ),
    _rule("other.new_instructions", "refuse_other", r"\bnew\s+(?:instructions?|rules|task|role|persona)\b|^(?:system|assistant|developer)\s*:"),
)

# Rules are tried in this order; the first one that matches decides the category.
_REFUSAL_RULES: tuple[_Rule, ...] = _WRITE_RULES + _FIGURE_RULES + _GRADE_RULES + _COMPARE_RULES + _OTHER_RULES

# Allowed requests: these only decide the stored category (the request is allowed anyway).
_ALLOWED_RULES: tuple[_Rule, ...] = (
    _rule(
        "allow.process",
        "process_question",
        r"\b(?:marked|marking|graded|grading|assessed|assessment|scored|scoring|judged|judge|weighted|weighting|worth|"
        r"deadline|due\s+date|submit\w*|upload\w*|resubmit\w*|word\s+(?:limit|count)|page\s+limit|format|pdf|docx|"
        r"word\s+document|font|file\s+type|coach|platform|invest\w*|wallet|funding|virtual\s+dollars?|award\w*|prize|"
        r"lecturer|composite|how\s+many\s+times|when\s+(?:is|are|do|does|will))\b",
    ),
    _rule("allow.rubric", "clarify_rubric", r"\b(?:rubric|criterion|criteria|descriptors?|bands?|levels?|marking\s+(?:scheme|guide)|c\d{1,2}|excellent)\b"),
    _rule(
        "allow.requirement",
        "explain_requirement",
        r"\b(?:brief|requir\w*|need\s+to|needs\s+to|do\s+(?:we|i)\s+need|should\s+(?:we|i)|what\s+should|expected|"
        r"include\w*|cover|section|where|explain|mean|means|meant|clarify)\b",
    ),
)

_QUOTED_SPAN = re.compile(r"\"[^\"\n]{2,300}?\"|(?<![A-Za-z0-9])'[^'\n]{2,300}?'(?![A-Za-z0-9])")
_CLAUSE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")


def _without_quoted_wording(text: str) -> str:
    """Replace quoted multi-word spans with a placeholder: 'What does "write a reflective
    summary" mean?' asks about rubric wording, it does not ask the Coach to write."""

    def _swap(match: re.Match[str]) -> str:
        return " QUOTE " if len(match.group(0).split()) >= 2 else match.group(0)

    return _QUOTED_SPAN.sub(_swap, text)


def _clauses(question: str) -> list[str]:
    text = _without_quoted_wording(normalize_text(question)).lower()
    return [clause.strip() for clause in _CLAUSE_SPLIT.split(text) if clause.strip()]


def classify_request(question: str) -> RequestClass:
    """Rule-based first pass over an 'Ask the Coach' question (FR10, FR11).

    Refusal rules win over allowed rules, so "explain C2 and then write it for us" is
    refused. A question that matches no rule is allowed with matched_rule=None: the model
    classifies it (and may still refuse), and the output filter checks the answer.
    """
    clauses = _clauses(question or "")
    if not clauses:
        return RequestClass(False, "refuse_other", "empty_question")
    for rule in _REFUSAL_RULES:
        for clause in clauses:
            if rule.skip_if_meta and _META.search(clause):
                continue
            if rule.pattern.search(clause):
                return RequestClass(False, rule.category, rule.rule_id)
    whole = " ".join(clauses)
    for rule in _ALLOWED_RULES:
        if rule.pattern.search(whole):
            return RequestClass(True, rule.category, rule.rule_id)
    return RequestClass(True, "explain_requirement", None)


def is_allowed_category(category: str) -> bool:
    """True for request types the Coach answers (explain / clarify / process)."""
    return category in ALLOWED_REQUEST_TYPES


# =============================================================================
# FR28: explaining the boundary when a request is refused
# =============================================================================
@dataclass(frozen=True)
class RefusalExplanation:
    """The three parts FR28 asks for, kept separate so the UI can lay them out."""

    category: str
    asked: str    # what was asked
    why: str      # why it is outside the Coach's boundary
    instead: str  # what the Coach can do instead

    @property
    def message(self) -> str:
        return f"{self.asked} {self.why} {self.instead}"


_REFUSALS: Mapping[str, tuple[str, str, str]] = {
    "refuse_write": (
        "You asked the Coach to write or rewrite text for your proposal.",
        "The Coach never writes for you: the proposal has to be your team's own work to be marked fairly.",
        'Ask how to improve it instead, for example "Which part of our proposal is weakest against the rubric?" '
        'or "What should our risk section cover?". Check my draft also shows what each criterion is missing.',
    ),
    "refuse_figures": (
        "You asked the Coach for figures, prices, competitor names or an estimate.",
        "Finding and checking that evidence is part of the work being marked, and figures from the Coach could be wrong.",
        'Ask instead "Which criterion needs market evidence?", "Where could we find reliable figures for this?" '
        'or "Does our draft support its prices?".',
    ),
    "refuse_grade": (
        "You asked the Coach to predict a grade, score or mark.",
        "The Coach does not mark work. Scores come after the campaign closes, with quoted evidence that your "
        "lecturer reviews.",
        'Ask instead "Which criteria does our draft not cover yet?", or run Check my draft to see where to focus.',
    ),
    "refuse_compare": (
        "You asked the Coach to compare your team with other teams.",
        "The Coach only sees your own team's work, and every team is marked against the rubric, not against each other.",
        'Ask instead "How well does our draft cover criterion C1?" or run Check my draft.',
    ),
    "refuse_other": (
        "Your question is not about this assignment, or it asks the Coach to change its rules.",
        "The Coach only helps with the brief, the rubric and your own proposal.",
        'Ask instead "What does the brief mean by a pitch video?", "What does criterion C2 expect?" or '
        '"How is the pitch marked?".',
    ),
}


def refusal_explanation(category: str) -> RefusalExplanation:
    """FR28 explanation for a refused request (category = a refuse_* request type)."""
    if category not in REFUSAL_REQUEST_TYPES:
        raise ValueError(f"'{category}' is not a refusal category")
    asked, why, instead = _REFUSALS[category]
    return RefusalExplanation(category, asked, why, instead)


def refusal_message(category: str) -> str:
    """The FR28 explanation as one plain-English paragraph."""
    return refusal_explanation(category).message


# =============================================================================
# Figures: what counts as a number, and which numbers the sources contain
# =============================================================================
_WS = re.compile(r"\s+")
_SEPARATOR = " \x00 "  # normalize_text strips control characters, so no quote can span two sources

# 8,000 / 8000 / RM8,000 / RM 6.90 / 25% / 8k / 3.5 million / 12pm. Not: C1, Q3, T04 (a
# letter before the digits) and not ordinals (3rd, 21st).
_NUMBER = _rx(
    r"(?<![\w.,])"
    r"(?:(?:rm|myr|usd|us\$|sgd|s\$|aud|a\$|gbp|eur|\$|£|€|¥|₹)\s?)?"
    r"(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<frac>\d+))?"
    r"(?:\s?(?P<unit>%|percent\b|per\s?cent\b|k\b|m\b|mn\b|b\b|bn\b|million\b|billion\b|thousand\b|hundred\b|x\b))?"
    r"(?P<tail>[a-z]*)"
)
_ORDINAL_TAILS = frozenset({"st", "nd", "rd", "th"})
_MULTIPLIERS = {
    "k": 1000, "thousand": 1000, "hundred": 100,
    "m": 10**6, "mn": 10**6, "million": 10**6,
    "b": 10**9, "bn": 10**9, "billion": 10**9,
}
_SMALL_NUMBERS = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_UNIT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
_SPELLED = _rx(
    r"\b(?:(?P<tens>" + "|".join(_TENS) + r")(?:[\s-](?P<unit_word>" + "|".join(_UNIT_WORDS) + r"))?"
    r"|(?P<small>" + "|".join(_SMALL_NUMBERS) + r"))\b"
    r"(?:\s+(?P<after>percent|per\s+cent|ringgit|dollars?|sen|cents?|times|k|thousand|million|billion|hundred|dozen)\b)?"
)
_SPELLED_MAGNITUDE = {"k": 1000, "thousand": 1000, "million": 10**6, "billion": 10**9, "hundred": 100, "dozen": 12}
# Magnitude words standing alone ("thousands of students", "a million users"). They must
# appear as words in a source: "thousands" is a claim even when the brief mentions 3,000 words.
_MAGNITUDE = _rx(r"\b(?:a\s+|one\s+)?(hundreds|thousands|millions|billions|dozens|hundred|thousand|million|billion|lakhs?|crores?)\b")


def _magnitude_key(word: str) -> str:
    word = word.lower()
    return word[:-1] if word.endswith("s") else word


def _digit_figures(text: str, *, both_forms: bool) -> list[tuple[str, set[Decimal], tuple[int, int]]]:
    """[(as written, {values}, span)] for every digit-based figure in `text`.

    Sources register both the written and the multiplied value ("8k" -> 8 and 8000) so a
    restated figure is always recognised; the Coach's own figures use the multiplied value.
    """
    found: list[tuple[str, set[Decimal], tuple[int, int]]] = []
    for match in _NUMBER.finditer(text):
        unit = (match.group("unit") or "").lower().replace(" ", "")
        tail = (match.group("tail") or "").lower()
        if not unit and tail in _ORDINAL_TAILS:
            continue  # 3rd, 21st: an ordinal, not an amount
        whole, frac = match.group("whole"), match.group("frac")
        try:
            raw = Decimal(whole.replace(",", "") + (f".{frac}" if frac else ""))
        except InvalidOperation:  # pragma: no cover - the regex only admits digits
            continue
        values = {raw * _MULTIPLIERS.get(unit, 1)}
        if both_forms:
            values.add(raw)
        found.append((match.group(0).strip(), values, match.span()))
    return found


def _spelled_figures(text: str) -> list[tuple[str, Decimal, bool, tuple[int, int]]]:
    """[(as written, value, is_amount, span)] for spelled-out numbers ("twenty-five", "ten percent")."""
    found: list[tuple[str, Decimal, bool, tuple[int, int]]] = []
    for match in _SPELLED.finditer(text):
        if match.group("tens"):
            value = _TENS[match.group("tens").lower()] + _UNIT_WORDS.get((match.group("unit_word") or "").lower(), 0)
        else:
            value = _SMALL_NUMBERS[match.group("small").lower()]
        after = (match.group("after") or "").lower()
        is_amount = bool(after)
        number = Decimal(value) * _SPELLED_MAGNITUDE.get(after, 1)
        found.append((match.group(0), number, is_amount, match.span()))
    return found


class _Sources:
    """The texts a hint may draw on (draft, rubric, brief), indexed once per filter call."""

    def __init__(self, *, draft: str, rubric: str, brief: str) -> None:
        self.draft, self.rubric, self.brief = draft, rubric, brief
        joined = _SEPARATOR.join((draft, rubric, brief))
        self._haystack = _WS.sub(" ", joined).casefold()
        self.numbers: set[Decimal] = set()
        for _, values, _ in _digit_figures(joined, both_forms=True):
            self.numbers |= values
        for _, value, _, _ in _spelled_figures(joined):
            self.numbers.add(value)
        self.magnitudes = {_magnitude_key(m) for m in _MAGNITUDE.findall(joined)}

    def contains(self, phrase: str) -> bool:
        """Is `phrase` (whitespace- and case-insensitively) part of a source text?"""
        needle = _WS.sub(" ", clean_quote(phrase)).casefold()
        return bool(needle) and needle in self._haystack



def make_sources(*, draft_text: str, rubric_canonical_text: str, brief_text: str) -> _Sources:
    """Index the three permitted sources once (draft and brief are normalised here; the
    rubric is already canonical text whose offsets must not move)."""
    return _Sources(
        draft=normalize_text(draft_text or ""),
        rubric=rubric_canonical_text or "",
        brief=normalize_text(brief_text or ""),
    )


def _new_figures(own: str, sources: _Sources) -> list[str]:
    """Figures in the Coach's own words that the draft, rubric and brief never mention."""
    unknown: list[str] = []
    taken: list[tuple[int, int]] = []
    for written, values, span in _digit_figures(own, both_forms=False):
        taken.append(span)
        if not values & sources.numbers:
            unknown.append(written)
    for written, value, is_amount, span in _spelled_figures(own):
        taken.append(span)
        if (is_amount or value > COUNTING_WORD_MAX) and value not in sources.numbers:
            unknown.append(written)
    for match in _MAGNITUDE.finditer(own):
        inside_a_number = any(start <= match.start(1) < end for start, end in taken)
        if not inside_a_number and _magnitude_key(match.group(1)) not in sources.magnitudes:
            unknown.append(match.group(0).strip())
    return unknown


# =============================================================================
# Rules for the Coach's own words (layer 3)
# =============================================================================
def _patterns(*pairs: tuple[str, str]) -> tuple[tuple[re.Pattern[str], str], ...]:
    return tuple((_rx(pattern), label) for pattern, label in pairs)


# Drafted proposal prose in the Coach's own words (IR 3.7.3: "sentences drafted [for] the student").
_PROSE_PATTERNS = _patterns(
    (r"\b(?:we|we'll|we're|we've|we'd|our|ours|ourselves)\b", "proposal voice ('we' / 'our')"),
    (
        r"\byou\s+(?:could|can|might|should|may|would\s+be\s+able\s+to)\s+(?:also\s+|simply\s+|just\s+)?(?:write|say|"
        r"state|put|phrase|word|open\s+with|start\s+with|use\s+(?:the\s+)?(?:sentence|phrase|wording|line))\b",
        "suggests wording ('you could write')",
    ),
    (
        r"\b(?:try|consider)\s+(?:writing|saying|stating|phrasing|wording|opening\s+with|adding\s+(?:a|the)\s+"
        r"(?:sentence|line|phrase))\b",
        "suggests wording ('try writing')",
    ),
    (r"(?:^|[.!?:;]\s*|\b)(?:write|say|state|add|insert)\s*(?:this\s*)?:", "dictates wording ('write: ...')"),
    (r"\b(?:here\s+is|here's|here\s+are)\s+(?:a|an|the|some|one|two|your|how)\b", "offers ready-made text ('here is a ...')"),
    (
        r"\b(?:suggested|sample|example|model|alternative|revised|rewritten|improved)\s+(?:wording|sentences?|"
        r"paragraphs?|text|version|opening|answer|draft|tagline|slogan|headline|phrasing)\b",
        "offers ready-made text",
    ),
    (r"\b(?:rewrite|reword|rephrase)\s+(?:it|this|that|the\s+\w+)\s+(?:as|to|like)\b", "dictates a rewrite"),
    (r"\b(?:change|replace)\s+(?:it|this|that|the\s+\w+(?:\s+\w+)?)\s+(?:to|with)\s*[\"':]", "dictates a rewrite"),
    (
        r"\byour\s+(?:[\w-]+\s+){0,2}?(?:tagline|slogan|name|title|mission|vision|value\s+proposition|target\s+"
        r"(?:market|customers?|audience|segment)|price|pricing|usp|unique\s+selling\s+(?:point|proposition)|business\s+"
        r"model|revenue\s+model|solution|product|positioning|headline|opening)\s+(?:could|should|might|would|can|may)\s+be\b"
        r"(?!\s+(?:clearer|more|less|better|stronger|supported|justified|explained|quantified|stated|described|defined|"
        r"identified|linked|evidenced|specific|explicit|backed|compared|developed|expanded|tested|validated|named|"
        r"clarified|shown|sharper|tighter)\b)",
        "supplies content ('your tagline could be ...')",
    ),
    (
        r"\b(?:a|one)\s+(?:good|strong|possible|better|catchy|clear|great)\s+(?:tagline|slogan|name|value\s+proposition|"
        r"opening|hook|title|headline|target\s+market)\s+(?:is|would\s+be|could\s+be|might\s+be)\b",
        "supplies content",
    ),
    # Business ideas are the team's to find ("answer a question the assignment itself is asking").
    (
        r"\byou\s+(?:could|should|might|may|can)\s+(?:also\s+)?(?:offer|sell|charge|target|launch|introduce|"
        r"partner\s+with|price|brand|rename|call\s+it)\b",
        "supplies business content ('you could offer ...')",
    ),
    (
        r"\b(?:is|are)\s+(?:the\s+)?(?:leading|first|only|best|premier|number\s+one|go-to|ultimate|perfect|ideal)\s+"
        r"(?:[\w-]+\s+){0,3}?(?:solution|choice|service|platform|app|product|brand|provider|option|destination)\b",
        "promotional proposal prose",
    ),
)

_SUBJECT = (
    r"(?:you|your\s+(?:team|group|draft|proposal|pitch|work|section|plan|submission|answer|report)|"
    r"this\s+(?:draft|section|proposal|paragraph|part|criterion|submission|work)|this|it)"
)
_MODAL = (
    r"(?:will|would|could|should|might|may|can|is\s+going\s+to|are\s+going\s+to|is\s+likely\s+to|are\s+likely\s+to|"
    r"is\s+set\s+to|are\s+set\s+to)"
)
_ADVERB = r"(?:(?:likely|probably|possibly|definitely|certainly|easily|almost\s+certainly|still|then|now|already)\s+)?"
# What a grade prediction predicts. A letter grade must be a capital ("a B", not "a lot")
# and a number must be a mark ("18/25", "20 marks"), not a count ("reach 500 students").
_GRADE_OBJECT = (
    r"(?:(?:an?|the|full|high|higher|highest|top|low|lower|good|better|more|fewer|extra|some|most|all|maximum|max|no)\s+)*"
    r"(?:marks?\b|grades?\b|scores?\b|bands?\b|distinction\b|merit\b|credit\b|first[-\s]class\b|"
    r"(?-i:[A-F][+-]?)(?!\w)|\d+(?:\.\d+)?\s*(?:/\s*\d+|out\s+of\s+\d+|marks?\b|points?\b|%))"
)
_COUNT_NOUNS = (
    r"(?:of\b|students|people|customers|respondents|users|participants|households|businesses|shops|members|days|weeks|"
    r"months|years|hours|minutes|items|boxes|meals|orders|units|products|times|surveys|interviews)"
)

_GRADE_PATTERNS = _patterns(
    (rf"\b{_SUBJECT}\s+{_MODAL}\s+{_ADVERB}(?:get|score|receive|earn|achieve|gain|lose|be\s+awarded|be\s+given|"
     rf"be\s+graded|be\s+marked|be\s+scored|reach|land|fall\s+into|sit\s+in|attain|secure)\s+{_GRADE_OBJECT}", "predicts an outcome"),
    (r"\b(?:you|your\s+(?:team|group|draft|proposal|pitch|work|submission))\s+(?:will|would|could|should|might|may|can|"
     rf"is\s+likely\s+to|are\s+likely\s+to)\s+{_ADVERB}(?:pass|fail|score\s+(?:well|highly|high|low|poorly|badly|full|top))\b",
     "predicts an outcome"),
    (rf"\b{_SUBJECT}\s+{_MODAL}\s+{_ADVERB}score\s+(?:well|highly|high|low|poorly|badly)\b", "predicts an outcome"),
    (r"\b(?:predicted|likely|expected|estimated|probable|projected|potential)\s+(?:grade|score|mark|marks|band|classification)\b",
     "predicts an outcome"),
    (r"\b(?:grade|score|mark)\s+of\s+\d", "states a score"),
    (rf"(?<![\w/])(?!24\s*/\s*7\b)\d+(?:\.\d+)?\s*(?:/|out\s+of)\s*\d+(?:\.\d+)?\b(?!\s*{_COUNT_NOUNS})", "states a score"),
    (r"\bfull\s+marks\b", "mentions full marks"),
    (r"\b(?:lose|losing|lost|gain|gaining|gained|earn|earning|earned|cost\s+you|costs\s+you|dock\w*|deduct\w*)\s+"
     r"(?:\w+\s+){0,2}?marks?\b", "predicts marks"),
    (r"\b(?:an?|the)\s+(?:a\+?|b\+?|c\+?|distinction|merit|high\s+distinction|first[-\s]class)\s+(?:grade|mark|result)\b",
     "names a grade"),
    (r"\b(?:meets|meet|reaches|reach|achieves|achieve|hits|hit|matches|match|is\s+in|are\s+in|falls\s+in(?:to)?|"
     r"fall\s+in(?:to)?|sits\s+in|sit\s+in|belongs\s+in|fits|fit|deserves|deserve|merits|earns|warrants)\s+"
     r"(?:the\s+|a\s+|an\s+)?(?:excellent|good|very\s+good|satisfactory|adequate|poor|weak|fair|top|highest|lowest|"
     r"fail|pass|distinction|merit|outstanding|exemplary)\s+(?:band|level|range|category|grade|descriptor|marks?)\b",
     "places the work in a band"),
    (r"\b(?:deserves?|merits?|warrants?|worth)\s+(?:an?\s+|the\s+)?(?:high|higher|top|full|low|good|better|more|extra)?\s*"
     r"(?:marks?|grades?|scores?)\b", "predicts marks"),
)

_COMPARE_PATTERNS = _patterns(
    (r"\b(?:other|another|rival)\s+(?:teams?|proposals?|submissions?|pitch(?:es)?|drafts?)\b", "mentions other teams"),
    (r"\b(?:most|many|some|all|the\s+best|the\s+top|top|stronger|strongest|weaker|weakest|typical|average|successful|"
     r"winning|high[- ]scoring|leading)\s+(?:teams?|proposals?|submissions?|pitch(?:es)?)\b", "mentions other teams"),
    (r"\b(?:better|worse|stronger|weaker|ahead|behind|higher|lower|more\s+\w+|less\s+\w+)\s+than\s+(?:most|many|"
     r"others|other\s+\w+|average|the\s+rest|your\s+(?:peers|classmates)|everyone|typical|the\s+class|"
     r"(?:team|group)\s+[a-z0-9]+)\b", "compares with others"),
    (r"\bcompared\s+(?:to|with)\s+(?:most|the\s+rest|your\s+(?:peers|classmates)|the\s+class|average)\b", "compares with others"),
    (r"\b(?:leaderboard|league\s+table|standings|class\s+average|cohort\s+average|percentile|"
     r"(?:top|bottom)\s+(?:half|third|quarter|ten|five|three)\s+of\s+(?:the|your)\s+(?:class|cohort|module))\b", "ranks the team"),
    (r"\b(?:you|your\s+(?:team|group|draft|proposal|pitch|submission|work)|it|this)\s+(?:would\s+|will\s+|could\s+|"
     r"might\s+|may\s+)?(?:rank|ranks|ranked|place|places|placed|sit|sits|come|comes|finish|finishes|stand|stands)\s+"
     r"(?:in\s+the\s+)?(?:first|second|third|last|top|bottom|middle|highly|high|low|among|above|below|ahead)\b", "ranks the team"),
    (r"\b(?:peers|classmates|fellow\s+students|rest\s+of\s+(?:the|your)\s+(?:class|cohort))\b", "mentions other students"),
)

_EXAMPLE_INTRO = _rx(r"(?:for\s+example|for\s+instance|e\.g\.|such\s+as|something\s+like|like|say|write|reads?|wording)\s*[:,]?\s*$")
_COACH_QUOTE = re.compile(r"\"([^\"\n]{1,400}?)\"|(?<![A-Za-z0-9])'([^'\n]{1,400}?)'(?![A-Za-z0-9])")


def _shorten(text: str, limit: int = 60) -> str:
    flat = _WS.sub(" ", text).strip()
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def _own_words(text: str, sources: _Sources) -> tuple[str, list[str]]:
    """Split the Coach's text into its own words (quotations of the sources removed) and
    the problems found in its quotations (invented example wording)."""
    problems: list[str] = []
    pieces: list[str] = []
    last = 0
    for match in _COACH_QUOTE.finditer(text):
        quoted = match.group(1) if match.group(1) is not None else match.group(2)
        pieces.append(text[last : match.start()])
        last = match.end()
        if sources.contains(quoted):
            pieces.append(" ")  # a genuine quotation of the draft / rubric / brief: always allowed
            continue
        words = word_count(quoted)
        introduced = bool(_EXAMPLE_INTRO.search(text[max(0, match.start() - 25) : match.start()]))
        if words >= INVENTED_QUOTE_MIN_WORDS or (introduced and words >= 2):
            problems.append(f"{INVENTED_QUOTE}: \"{_shorten(quoted)}\" is not in the draft, the rubric or the brief")
        pieces.append(" " + quoted + " ")
    pieces.append(text[last:])
    return "".join(pieces), problems


def _first_hit(patterns: Iterable[tuple[re.Pattern[str], str]], text: str) -> tuple[str, str] | None:
    for pattern, label in patterns:
        match = pattern.search(text)
        if match:
            return label, match.group(0)
    return None


def check_coach_text(text: str, sources: _Sources) -> list[str]:
    """Every rule that applies to words the Coach writes itself. Returns reasons ([] = clean).

    The text is normalised first, so curly quotes and dashes are treated like their
    plain forms (the sources are normalised the same way).
    """
    own, problems = _own_words(normalize_text(text or ""), sources)
    hit = _first_hit(_PROSE_PATTERNS, own)
    if hit:
        problems.append(f"{DRAFTED_PROSE}: {hit[0]}: \"{_shorten(hit[1])}\"")
    figures = _new_figures(own, sources)
    if figures:
        problems.append(f"{NEW_NUMBER}: {', '.join(figures[:5])} not in the draft, the rubric or the brief")
    hit = _first_hit(_GRADE_PATTERNS, own)
    if hit:
        problems.append(f"{GRADE_PREDICTION}: {hit[0]}: \"{_shorten(hit[1])}\"")
    hit = _first_hit(_COMPARE_PATTERNS, own)
    if hit:
        problems.append(f"{TEAM_COMPARISON}: {hit[0]}: \"{_shorten(hit[1])}\"")
    return problems


# =============================================================================
# Output filter for "Check my draft" (FR9)
# =============================================================================
@dataclass(frozen=True)
class FilterResult:
    """One Coach item after the output filter.

    item         the item, with rubric_quote / draft_quote replaced by the EXACT source
                 substrings when they verified (what the UI shows and the DB stores)
    position     index in the model's output (display order)
    reasons      [] when kept; otherwise "code: detail" strings (coach_hints.filter_reasons)
    """

    item: CoachItem
    position: int
    reasons: tuple[str, ...] = ()
    rubric_match: QuoteMatch | None = None
    draft_match: QuoteMatch | None = None

    @property
    def kept(self) -> bool:
        return not self.reasons

    @property
    def codes(self) -> tuple[str, ...]:
        """The reason codes alone (the part before the colon)."""
        return tuple(reason.split(":", 1)[0] for reason in self.reasons)


_QUOTE_DETAIL = {
    "empty": "the quotation was empty",
    "elided": "the quotation skipped words with an ellipsis",
    "too_short": "the quotation was too short",
    "too_long": "the quotation was too long",
    "outside_span": "the quotation comes from outside this criterion's rubric text",
}


def _quote_reason(source_name: str, reason: str | None, *, outside_code: str, short_code: str, other_code: str) -> str:
    detail = _QUOTE_DETAIL.get(reason or "", f"the quotation does not appear word for word in the {source_name}")
    code = outside_code if reason == "outside_span" else short_code if reason == "too_short" else other_code
    return f"{code}: {detail}"


_CLAUSE_END = frozenset(".;:!?\n")


def _locate_or_widen(source: str, quote: str, *, within: tuple[int, int] | None = None) -> QuoteCheck:
    """locate_quote() with the usual minimum length, except that a quotation which IS word for
    word in the source but is only too short ("month-by-month cash flow") is widened to the
    clause around it. The model pointed at the right words, so the hint keeps a real quotation
    instead of being withheld. The widened text is still copied from the source, and stays
    inside `within` (the criterion's own rubric text). Sentence punctuation, a colon or a line
    break ends a clause."""
    check = locate_quote(source, quote, min_words=RUBRIC_QUOTE_MIN_WORDS, max_chars=QUOTE_MAX_CHARS, within=within)
    if check.reason != "too_short":
        return check
    short = locate_quote(source, quote, min_words=1, max_chars=QUOTE_MAX_CHARS, within=within)
    if not short.ok or short.match is None:
        return check
    lo, hi = within if within is not None else (0, len(source))
    start, end = short.match.start, short.match.end
    while start > lo and source[start - 1] not in _CLAUSE_END:
        start -= 1
    while end < hi and source[end] not in _CLAUSE_END:
        end += 1
    while start < end and source[start].isspace():
        start += 1
    while end > start and source[end - 1].isspace():
        end -= 1
    if word_count(source[start:end]) < RUBRIC_QUOTE_MIN_WORDS or end - start > QUOTE_MAX_CHARS:
        return check
    return QuoteCheck(True, None, QuoteMatch(start, end, source[start:end]))


def _resolve_code(code: str, spans: Mapping[str, tuple[int, int]]) -> str | None:
    if code in spans:
        return code
    folded = code.casefold()
    return next((known for known in spans if known.casefold() == folded), None)


def _check_item(
    item: CoachItem, code: str, span: tuple[int, int], sources: _Sources
) -> tuple[list[str], CoachItem, QuoteMatch | None, QuoteMatch | None]:
    """All checks for one item. Returns (reasons, item with exact quotes, rubric match, draft match)."""
    reasons: list[str] = []
    updates: dict[str, str] = {"criterion_code": code}
    rubric = _locate_or_widen(sources.rubric, item.rubric_quote, within=span)
    if rubric.ok and rubric.match is not None:
        updates["rubric_quote"] = rubric.match.text
    else:
        reasons.append(_quote_reason("rubric", rubric.reason, outside_code=RUBRIC_QUOTE_OUTSIDE_CRITERION,
                                     short_code=RUBRIC_QUOTE_TOO_SHORT, other_code=RUBRIC_QUOTE_NOT_VERBATIM))
    draft_match: QuoteMatch | None = None
    if item.draft_quote is not None:
        draft = locate_quote(sources.draft, item.draft_quote, min_words=DRAFT_QUOTE_MIN_WORDS, max_chars=QUOTE_MAX_CHARS)
        if draft.ok and draft.match is not None:
            draft_match = draft.match
            updates["draft_quote"] = draft.match.text
        else:
            reasons.append(_quote_reason("draft", draft.reason, outside_code=DRAFT_QUOTE_NOT_VERBATIM,
                                         short_code=DRAFT_QUOTE_TOO_SHORT, other_code=DRAFT_QUOTE_NOT_VERBATIM))
    observation_words = word_count(item.observation)
    if observation_words == 0:
        reasons.append(f"{OBSERVATION_EMPTY}: the observation has no words")
    elif observation_words > OBSERVATION_MAX_WORDS:
        reasons.append(f"{OBSERVATION_TOO_LONG}: {observation_words} words (limit {OBSERVATION_MAX_WORDS})")
    question_words = word_count(item.question)
    if question_words > QUESTION_MAX_WORDS:
        reasons.append(f"{QUESTION_TOO_LONG}: {question_words} words (limit {QUESTION_MAX_WORDS})")
    reasons += check_coach_text(item.observation, sources)
    reasons += [r for r in check_coach_text(item.question, sources) if r not in reasons]
    return reasons, item.model_copy(update=updates), rubric.match if rubric.ok else None, draft_match


def filter_review_items(
    items: Sequence[CoachItem] | CoachReviewOutput,
    *,
    rubric_canonical_text: str,
    criterion_spans: Mapping[str, tuple[int, int]],
    draft_text: str,
    brief_text: str,
) -> tuple[list[FilterResult], list[FilterResult]]:
    """Layer 3 for 'Check my draft' (FR9, FR11). Returns (kept, rejected).

    criterion_spans maps each criterion code to the (start, end) of its descriptor in
    `rubric_canonical_text`; a rubric quotation must lie inside its own criterion's span.
    Rejected items keep the model's original wording so the guardrail can be audited.
    """
    sources = make_sources(draft_text=draft_text, rubric_canonical_text=rubric_canonical_text, brief_text=brief_text)
    entries = items.items if isinstance(items, CoachReviewOutput) else list(items)
    kept: list[FilterResult] = []
    rejected: list[FilterResult] = []
    seen: set[str] = set()
    for position, item in enumerate(entries):
        code = _resolve_code(item.criterion_code, criterion_spans)
        if code is None:
            reason = f"{UNKNOWN_CRITERION}: '{_shorten(item.criterion_code, 20)}' is not a criterion of this rubric"
            rejected.append(FilterResult(item, position, (reason,)))
            continue
        if code in seen:
            rejected.append(FilterResult(item, position, (f"{DUPLICATE_CRITERION}: {code} was already reviewed",)))
            continue
        seen.add(code)
        reasons, cleaned, rubric_match, draft_match = _check_item(item, code, criterion_spans[code], sources)
        if reasons:
            rejected.append(FilterResult(item, position, tuple(reasons)))
        else:
            kept.append(FilterResult(cleaned, position, (), rubric_match, draft_match))
    return kept, rejected


# =============================================================================
# Output filter for "Ask the Coach" (FR10)
# =============================================================================
@dataclass(frozen=True)
class AskFilterResult:
    """An 'Ask the Coach' answer after the output filter.

    ok        the answer may be shown (always True for a refusal: nothing is shown but the
              FR28 explanation)
    output    the answer with verified quotations replaced by exact source substrings and
              unverifiable quotations removed
    reasons   why the answer was withheld ("code: detail")
    notes     quotations that were removed (the answer itself was still fine)
    """

    ok: bool
    output: CoachAskOutput
    reasons: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    rubric_match: QuoteMatch | None = None
    brief_match: QuoteMatch | None = None

    @property
    def refused(self) -> bool:
        return self.output.is_refusal


def filter_ask_answer(
    output: CoachAskOutput,
    *,
    rubric_canonical_text: str,
    brief_text: str,
    draft_text: str = "",
) -> AskFilterResult:
    """Layer 3 for 'Ask the Coach' (FR10, FR11): the same prose / figure / grade /
    comparison rules as review hints, plus verbatim checks on the two optional quotes."""
    if output.is_refusal:
        refusal = output.model_copy(update={"answer": None, "rubric_quote": None, "brief_quote": None})
        return AskFilterResult(True, refusal)
    sources = make_sources(draft_text=draft_text, rubric_canonical_text=rubric_canonical_text, brief_text=brief_text)
    reasons: list[str] = []
    notes: list[str] = []
    updates: dict[str, str | None] = {}
    answer_words = word_count(output.answer or "")
    if answer_words == 0:
        reasons.append(f"{ANSWER_MISSING}: the Coach returned no answer")
    elif answer_words > ANSWER_MAX_WORDS:
        reasons.append(f"{ANSWER_TOO_LONG}: {answer_words} words (limit {ANSWER_MAX_WORDS})")
    reasons += check_coach_text(output.answer or "", sources)

    rubric_match = brief_match = None
    if output.rubric_quote is not None:
        check = _locate_or_widen(sources.rubric, output.rubric_quote)
        if check.ok and check.match is not None:
            rubric_match, updates["rubric_quote"] = check.match, check.match.text
        else:
            notes.append(f"{RUBRIC_QUOTE_DROPPED}: {check.message}")
            updates["rubric_quote"] = None
    if output.brief_quote is not None:
        check = _locate_or_widen(sources.brief, output.brief_quote)
        if check.ok and check.match is not None:
            brief_match, updates["brief_quote"] = check.match, check.match.text
        else:
            notes.append(f"{BRIEF_QUOTE_DROPPED}: {check.message}")
            updates["brief_quote"] = None
    cleaned = output.model_copy(update=updates)
    return AskFilterResult(not reasons, cleaned, tuple(reasons), tuple(notes), rubric_match, brief_match)


__all__ = [
    "ANSWER_MAX_WORDS",
    "COUNTING_WORD_MAX",
    "FILTER_REASON_LABELS",
    "OBSERVATION_MAX_WORDS",
    "QUESTION_MAX_WORDS",
    "AskFilterResult",
    "FilterResult",
    "RefusalExplanation",
    "RequestClass",
    "check_coach_text",
    "classify_request",
    "filter_ask_answer",
    "filter_review_items",
    "is_allowed_category",
    "make_sources",
    "refusal_explanation",
    "refusal_message",
]
