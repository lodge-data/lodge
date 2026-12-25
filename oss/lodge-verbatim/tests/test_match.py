"""Normalised verbatim quote matching: what folds, what must still match."""

from __future__ import annotations

import pytest

from lodge_verbatim import (
    QuoteSearcher,
    find_quote,
    normalize_quote_text,
    prepare_quote,
)

SOURCE = (
    "The committee’s  report,\nissued on 3 May, called it a “first-rate” "
    "result — recog-\nnised by all. The well-\nknown ﬁndings followed…"
)


@pytest.mark.parametrize(
    "quote",
    [
        # Straight quote marks for curly ones, one space for a run and a line break.
        "The committee's report, issued on 3 May",
        # Double curly quotes, a non-breaking space and an em dash.
        'called it a "first-rate" result - recognised by all.',
        # A ligature and the ellipsis character.
        "findings followed...",
        # Leading and trailing whitespace is not significant.
        "   issued on 3 May  ",
    ],
)
def test_quote_matches_after_documented_normalisation(quote: str) -> None:
    match = find_quote(SOURCE, quote)
    assert match is not None
    assert match.hyphenation == "joined"
    # The source span it maps back to normalises to exactly the quote.
    assert (
        normalize_quote_text(SOURCE[match.start : match.end]).text
        == normalize_quote_text(quote).text
    )


def test_compound_word_split_at_a_line_break_keeps_its_hyphen() -> None:
    match = find_quote(SOURCE, "The well-known")
    assert match is not None
    assert match.hyphenation == "kept"
    assert SOURCE[match.start : match.end] == "The well-\nknown"


def test_offsets_map_back_to_the_exact_source_span() -> None:
    match = find_quote(SOURCE, "recognised by all")
    assert match is not None
    assert SOURCE[match.start : match.end] == "recog-\nnised by all"


@pytest.mark.parametrize(
    "quote",
    [
        "issued on 4 May",  # a changed number
        "the committee's report",  # case differs
        "The committee report",  # a word dropped
        "report issued on 3 May",  # punctuation removed
        "called it a first rate result",  # paraphrase
    ],
)
def test_quote_that_is_not_verbatim_does_not_match(quote: str) -> None:
    assert find_quote(SOURCE, quote) is None


def test_empty_quote_never_matches() -> None:
    assert find_quote(SOURCE, " \n\t ") is None


def test_normalised_text_keeps_a_source_index_per_character() -> None:
    normalized = normalize_quote_text("a —\n b")
    assert normalized.text == "a - b"
    assert len(normalized.source_index) == len(normalized.text)
    assert normalized.source_span(2, 3) == (2, 3)


def test_searcher_normalises_the_source_once_for_many_quotes() -> None:
    searcher = QuoteSearcher(SOURCE)
    assert searcher.find("issued on 3 May") is not None
    assert searcher.find("recognised by all") is not None
    assert searcher.find("never said") is None


def test_a_prepared_quote_gives_the_same_answer_as_the_raw_quote() -> None:
    searcher = QuoteSearcher(SOURCE)
    assert searcher.find(prepare_quote("recognised by all")) == searcher.find("recognised by all")


def test_a_soft_hyphen_is_invisible_to_matching() -> None:
    assert find_quote("inter­national trade", "international trade") is not None


@pytest.mark.parametrize("dash", ["‐", "‑", "‒", "–", "—", "―", "−"])
def test_every_listed_dash_folds_to_a_hyphen(dash: str) -> None:
    assert normalize_quote_text(f"a{dash}b").text == "a-b"
