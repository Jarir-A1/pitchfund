from app.rag.text import approx_tokens, locate_quote, normalize_text, overlap_ratio, word_count

SOURCE = normalize_text(
    "Market size\r\n\r\nAbout 8,000 students pass the Block D walkway\ndaily — our busiest hour is 12–1pm.\n\n\n"
    "We price at “RM6.90”, below the mall chains."
)


def test_normalisation_is_canonical():
    assert "\r" not in SOURCE and " " not in SOURCE and "—" not in SOURCE
    assert "\n\n\n" not in SOURCE
    assert '"RM6.90"' in SOURCE


def test_quote_matches_across_line_breaks_and_typography():
    check = locate_quote(SOURCE, "8,000 students pass the Block D walkway daily — our busiest hour", min_words=4)
    assert check.ok and check.match is not None
    assert SOURCE[check.match.start : check.match.end] == check.match.text
    assert "\n" in check.match.text  # original line break preserved in the stored quote


def test_boundary_punctuation_is_forgiven_but_words_are_not():
    assert locate_quote(SOURCE, '"We price at "RM6.90", below the mall chains."').ok
    assert not locate_quote(SOURCE, "We price at RM6.50, below the mall chains").ok
    assert locate_quote(SOURCE, "We price at RM6.50, below the mall chains").reason == "not_found"


def test_elisions_and_short_quotes_are_rejected():
    assert locate_quote(SOURCE, "About 8,000 students ... daily").reason == "elided"
    assert locate_quote(SOURCE, "students", min_words=4).reason == "too_short"


def test_within_and_prefer_spans():
    text = "alpha beta gamma. alpha beta gamma."
    second = text.index("alpha", 1)
    check = locate_quote(text, "alpha beta gamma", prefer=[(second, len(text))])
    assert check.ok and check.match.start == second
    assert locate_quote(text, "alpha beta gamma", within=(5, 20)).reason == "outside_span"


def test_counts_and_overlap():
    assert word_count("It's a 12-month cash-flow plan.") == 5
    assert approx_tokens("one two three") >= 3
    assert overlap_ratio("target market size", "the target market size is large") == 1.0
