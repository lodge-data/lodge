"""Matches land on word boundaries, Unicode forms agree, hyphens decide one by one."""

from __future__ import annotations

import unicodedata

import pytest

from lodge_verbatim import QuoteSearcher, find_quote, normalize_quote_text, prepare_quote

# --- word boundaries ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("Revenue was $4.25 million.", "$4.2"),  # a number cut short at the end
        ("Revenue was 14.2 million.", "4.2 million"),  # ...and at the start
        ("Revenue was 4.2 million.", "2 million"),  # the fraction of a decimal
        ("We sold 1,000 units.", "1,00"),
        ("We sold 1,000 units.", "000 units"),
        ("The cat sat.", "ca"),  # part of a word
        ("The concatenation", "cat"),
        ("a recog-\nnised result", "recog"),  # half of a hyphenated word
        ("a recog-\nnised result", "nised result"),
    ],
)
def test_a_quote_that_ends_inside_a_word_or_number_is_not_found(source: str, quote: str) -> None:
    assert find_quote(source, quote) is None


def test_a_later_occurrence_on_a_boundary_is_still_found() -> None:
    source = "It cost $4.25, then $4.2 flat."

    match = find_quote(source, "$4.2")

    assert match is not None
    assert source[match.start : match.end] == "$4.2"
    assert match.start == source.index("$4.2 ")


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("Revenue was $4.2 million.", "$4.2"),
        ("Revenue was $4.2.", "$4.2"),  # sentence punctuation is a boundary
        ("(4.2)", "4.2"),
        ("He said “stop”.", '"stop"'),  # a quote that starts with punctuation
        ("up 18%, again", "18%"),
        ("end-to-end", "to"),  # a hyphen is a boundary
    ],
)
def test_a_quote_on_word_boundaries_is_found(source: str, quote: str) -> None:
    assert find_quote(source, quote) is not None


# --- Unicode normal forms --------------------------------------------------------------


@pytest.mark.parametrize("source_form", ["NFC", "NFD"])
@pytest.mark.parametrize("quote_form", ["NFC", "NFD"])
def test_composed_and_decomposed_accents_match_each_other(
    source_form: str, quote_form: str
) -> None:
    text = "Le café de la rue Saint-Honoré"
    source = unicodedata.normalize(source_form, f"Il dit: {text}.")  # type: ignore[arg-type]
    quote = unicodedata.normalize(quote_form, text)  # type: ignore[arg-type]

    match = find_quote(source, quote)

    assert match is not None
    # The span covers the combining marks, not just their base letters.
    assert source[match.start : match.end] == unicodedata.normalize(source_form, text)  # type: ignore[arg-type]


def test_a_decomposed_letter_at_the_end_of_a_match_keeps_its_mark() -> None:
    source = "the word café here"

    match = find_quote(source, "word café")

    assert match is not None
    assert source[match.start : match.end] == "word café"


def test_an_accent_is_not_dropped() -> None:
    assert find_quote("the word café", "the word cafe") is None


def test_hangul_jamo_compose() -> None:
    syllables = "한국어"
    jamo = unicodedata.normalize("NFD", syllables)

    assert find_quote(f"<{jamo}>", syllables) is not None


def test_a_private_use_character_is_never_read_as_a_line_break_hyphen() -> None:
    assert find_quote("wellknown", "well-known") is None
    assert find_quote("wellknown", "wellknown") is None


# --- line-break hyphens -----------------------------------------------------------------


def test_each_line_break_hyphen_is_read_on_its_own() -> None:
    source = "a well-\nknown and recog-\nnised result"

    match = find_quote(source, "well-known and recognised")

    assert match is not None
    assert source[match.start : match.end] == "well-\nknown and recog-\nnised"
    assert match.hyphenation == "kept"


@pytest.mark.parametrize(
    ("quote", "hyphenation"),
    [
        ("wellknown and recognised", "joined"),
        ("well-known and recog-nised", "kept"),
        ("wellknown and recog-nised", "kept"),
    ],
)
def test_every_combination_of_readings_matches(quote: str, hyphenation: str) -> None:
    match = find_quote("a well-\nknown and recog-\nnised result", quote)

    assert match is not None
    assert match.hyphenation == hyphenation


def test_a_quote_copied_with_its_line_break_matches_either_source() -> None:
    quote = "recog-\nnised by all"

    assert find_quote("recognised by all", quote) is not None
    assert find_quote("recog-nised by all", quote) is not None
    assert find_quote("recog-\nnised by all", quote) is not None


def test_a_literal_hyphen_in_the_source_is_not_optional() -> None:
    assert find_quote("a well-known result", "wellknown") is None


def test_a_crlf_line_break_hyphen_joins() -> None:
    match = find_quote("recog-\r\nnised", "recognised")

    assert match is not None
    assert match.hyphenation == "joined"


# --- API shape ------------------------------------------------------------------------


def test_normalize_takes_a_hyphenation_literal() -> None:
    source = "well-\nknown"

    assert normalize_quote_text(source).text == "wellknown"
    assert normalize_quote_text(source, hyphenation="kept").text == "well-known"
    with pytest.raises(ValueError, match="hyphenation must be"):
        normalize_quote_text(source, hyphenation="both")  # type: ignore[arg-type]


def test_a_prepared_quote_exposes_both_readings_as_keys() -> None:
    prepared = prepare_quote("well-\nknown  “facts”")

    assert prepared.joined == 'wellknown "facts"'
    assert prepared.kept == 'well-known "facts"'
    assert not prepared.empty


def test_one_prepared_quote_searches_many_sources() -> None:
    prepared = prepare_quote("the strongest quarter")
    pages = ["nothing here", "it was the strongest quarter yet", "the strongest quarters"]

    found = [QuoteSearcher(page).find(prepared) is not None for page in pages]

    assert found == [False, True, False]


# --- digits that read the same but mean something else ---------------------------------


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("the area is 5² m", "the area is 52 m"),
        ("Output reached 10⁶ units.", "106 units"),
        ("water is H₂O", "H2O"),
        ("see note ① below", "see note 1 below"),
        ("add ½ cup", "add 12 cup"),
    ],
)
def test_superscripts_subscripts_and_circled_digits_are_not_plain_digits(
    source: str, quote: str
) -> None:
    assert find_quote(source, quote) is None


def test_a_superscript_still_matches_itself() -> None:
    match = find_quote("the area is 5² m", "area is 5² m")

    assert match is not None
    assert (match.start, match.end) == (4, 16)


def test_wide_digits_still_read_as_plain_digits() -> None:
    assert find_quote("total ４２ units", "total 42 units") is not None


# --- numbers with signs and ranges -----------------------------------------------------


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("Margin was −4.2% in Q3.", "4.2% in Q3"),
        ("Margin was -4.2% in Q3.", "4.2% in Q3"),
        ("Margin was +4.2% in Q3.", "4.2% in Q3"),
        ("about 1/2 million users", "2 million users"),
        ("between 1-2 million users", "2 million users"),
        ("between 1-2 million users", "between 1"),
        ("opens at 10:30 daily", "30 daily"),
    ],
)
def test_a_quote_cannot_cut_a_signed_number_or_a_range(source: str, quote: str) -> None:
    assert find_quote(source, quote) is None


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("Margin was −4.2% in Q3.", "−4.2% in Q3"),
        ("between 1-2 million users", "1-2 million users"),
        ("score - 4 points", "4 points"),
    ],
)
def test_the_whole_number_still_matches(source: str, quote: str) -> None:
    assert find_quote(source, quote) is not None


# --- private-use characters ------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("code  here", "code � here"),
        ("code � here", "code  here"),
        ("code  here", "code  here"),
        ("code  here", "code  here"),
    ],
)
def test_private_use_input_never_collides_with_other_characters(source: str, quote: str) -> None:
    assert find_quote(source, quote) is None


@pytest.mark.parametrize("char", ["", "", ""])
def test_private_use_input_matches_itself(char: str) -> None:
    match = find_quote(f"code {char} here", f"code {char} here")

    assert match is not None
    assert (match.start, match.end) == (0, 11)


def test_a_hyphen_after_a_digit_is_not_a_line_break_hyphen() -> None:
    # Only a hyphen between two letters joins a word across a line break.
    assert find_quote("Section 5-\nthing here", "5thing") is None


@pytest.mark.parametrize(
    ("source", "quote", "start"),
    [
        ("the end.Next part", "the end.", 0),  # ends in punctuation beside a letter
        ("x(see note)", "(see note)", 1),  # starts in punctuation beside a letter
    ],
)
def test_a_quote_edge_that_is_punctuation_never_continues_a_word(
    source: str, quote: str, start: int
) -> None:
    match = find_quote(source, quote)

    assert match is not None and match.start == start
