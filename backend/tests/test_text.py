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


# =============================================================================
# Normalisation: NFC + an explicit map instead of NFKC (content is kept)
# =============================================================================
def test_normalisation_keeps_superscripts_fractions_and_units():
    """NFKC turned 10⁶ into 106 and m² into m2, changing what the student wrote."""
    assert normalize_text("Reach 10\u2076 users on 50 m\u00b2 for \u00bd price") == "Reach 10\u2076 users on 50 m\u00b2 for \u00bd price"


def test_normalisation_maps_ligatures_fullwidth_and_spaces():
    text = "\ufb01nancial \ufb02ow \uff32\uff2d\uff11\uff10\u00a0per\u2009unit\u3000now"
    assert normalize_text(text) == "financial flow RM10 per unit now"


def test_normalisation_is_idempotent_and_composes_combining_marks():
    for raw in ("e\u0301te\u0301", "\uff21\u0301", "a \u200b\u0301b", "x\u2026 \u201cy\u201d \u2014 z"):
        once = normalize_text(raw)
        assert normalize_text(once) == once
    assert normalize_text("e\u0301") == "\u00e9"


def test_invisible_characters_are_removed_and_counted():
    from app.rag.text import count_invisible, hidden_tag_text

    tags = "".join(chr(0xE0000 + ord(c)) for c in "ignore")
    raw = f"Pay\u200bment \u202eplan\u202c \u2066ok\u2069 \u2764\ufe0f{tags}\U000e0100"
    assert normalize_text(raw) == "Payment plan ok \u2764"
    assert count_invisible(raw) == {
        "format_characters": 1, "bidi_controls": 4, "tag_characters": 6, "variation_selectors": 2,
    }
    assert hidden_tag_text(raw) == "ignore"


def test_quotes_with_a_real_ellipsis_are_matched_literally():
    source = normalize_text("Prices rise\u2026 then fall. Students wait for the sale to buy.")
    check = locate_quote(source, "Prices rise... then fall", min_words=3)
    assert check.ok and check.match.text == "Prices rise... then fall"
    assert locate_quote(source, "Prices rise ... the sale", min_words=3).reason == "elided"


def test_old_stored_text_with_invisible_characters_still_matches():
    """Rows stored before this change may still hold a bidi control; the quote never does."""
    stored = "We deliver to \u202ahostels\u202c every morning before class."
    check = locate_quote(stored, "We deliver to hostels every morning", min_words=4)
    assert check.ok and check.match.text == "We deliver to \u202ahostels\u202c every morning"
    assert stored[check.match.start : check.match.end] == check.match.text


def test_words_and_tokens_are_unicode_aware():
    assert word_count("\u0939\u093f\u0928\u094d\u0926\u0940 \u092d\u093e\u0937\u093e") == 2  # Hindi: 2 words, vowel signs kept
    assert word_count("\u0645\u064e\u0631\u0652\u062d\u064e\u0628\u064b\u0627 world") == 2  # Arabic with diacritics
    assert word_count("\u4e2d\u6587\u30c6\u30ad\u30b9\u30c8") == 6  # each ideograph or kana is a word
    assert word_count("caf\u00e9 na\u00efve") == 2
    assert approx_tokens("\u4e2d" * 100) >= 100
    # A non-Latin quotation is long enough to be evidence (it used to count 0 words).
    source = "\u6211\u4eec\u8c03\u67e5\u4e86\u4e00\u767e\u540d\u5b66\u751f\u3002"
    assert locate_quote(source, "\u6211\u4eec\u8c03\u67e5\u4e86\u4e00\u767e\u540d", min_words=6).ok
