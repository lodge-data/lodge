"""Hyphen search: line-break hyphens read joined or kept, in bounded time."""

from __future__ import annotations

import time

import pytest

from lodge_verbatim import QuoteMatch, QuoteSearcher, _match, find_quote, prepare_quote

# Every source below has a line-break hyphen, so the quote takes the hyphen
# search and not the plain substring search.
_ELSEWHERE = ", recog-\nnised"


def _span(match: QuoteMatch | None) -> tuple[int, int, str] | None:
    return None if match is None else (match.start, match.end, match.hyphenation)


# --- time ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("ending", "expected"), [("Z", None), ("Y", (0, 122, "joined"))])
def test_many_line_break_hyphens_on_both_sides_search_quickly(
    ending: str, expected: tuple[int, int, str] | None
) -> None:
    # Each marker could be read by the joiner before a hyphen, the hyphen, or
    # the joiner after it, which once took 3**40 tries for a failing quote.
    body = "a-\n" * 40 + "a"
    searcher = QuoteSearcher(body + "Y")

    started = time.perf_counter()
    match = searcher.find(body + ending)
    elapsed = time.perf_counter() - started

    assert _span(match) == expected
    assert elapsed < 0.5


def test_a_quote_opening_with_a_hyphen_checks_each_candidate_in_bounded_time() -> None:
    # Every "x" is a candidate whose hyphen is missing. Looking back from each
    # one only as far as the quote's leading hyphens can read keeps the search
    # linear in the source.
    source = "x " * 50_000 + _ELSEWHERE

    started = time.perf_counter()
    match = find_quote(source, "-x")
    elapsed = time.perf_counter() - started

    assert match is None
    assert elapsed < 0.5


# --- hyphens before the first letter ------------------------------------------------------


def test_a_long_quote_that_occurs_nowhere_fails_in_one_pass_over_a_hyphenated_source() -> None:
    # One line-break hyphen sends the search down the pattern path. A long
    # quote sharing a prefix with every source position must still fail in
    # about the time of a substring search, not one attempt per position.
    source = "ex-\nample " + "a" * 400_000
    quote = "a" * 5_000 + "b"

    started = time.perf_counter()
    found = find_quote(source, quote)
    elapsed = time.perf_counter() - started

    assert found is None
    assert elapsed < 2.0


def test_a_leading_hyphen_reads_the_nearest_source_hyphen() -> None:
    assert _span(find_quote("--x" + _ELSEWHERE, "-x")) == (1, 3, "joined")


def test_a_leading_hyphen_reads_a_line_break_hyphen_kept() -> None:
    assert _span(find_quote("well-\nknown", "-known")) == (4, 11, "kept")


def test_a_retry_after_a_word_boundary_does_not_reuse_earlier_hyphens() -> None:
    # "-x" at 1 runs on into "y". The retry starts at 2, past the only hyphen
    # that could precede that "x", so the next match is the later one.
    assert _span(find_quote("--xy -x" + _ELSEWHERE, "-x")) == (5, 7, "joined")


def test_a_search_never_starts_before_its_position() -> None:
    pattern = prepare_quote("-x").pattern

    assert pattern.search("--x", _match._Projection.of("--x"), 1) == (1, 3, False)
    assert pattern.search("--x", _match._Projection.of("--x"), 2) is None


def test_no_joiner_comes_before_the_first_character() -> None:
    # A marker before "-x" could only be skipped by a joiner in front of the
    # quote's hyphen, and there is none, so the match starts at the hyphen.
    assert prepare_quote("-x").pattern.search("-x", _match._Projection.of("-x"), 0) == (
        1,
        3,
        False,
    )


# --- hyphens between letters --------------------------------------------------------------


def test_a_quote_hyphen_needs_a_source_hyphen() -> None:
    assert find_quote("ab" + _ELSEWHERE, "a-b") is None


def test_a_quote_hyphen_reads_one_source_hyphen_not_two() -> None:
    assert find_quote("a--b" + _ELSEWHERE, "a-b") is None
    assert _span(find_quote("a--b a-b" + _ELSEWHERE, "a-b")) == (5, 8, "joined")


def test_a_rejected_candidate_moves_the_search_on_by_one() -> None:
    # The candidate at 0 has no hyphen between its dots, and the next one
    # starts right after it.
    assert _span(find_quote("..-." + _ELSEWHERE, ".-.")) == (1, 4, "joined")


def test_a_joiner_skips_a_marker_after_a_hyphen() -> None:
    # The normaliser never puts a marker beside a hyphen, but the reader
    # handles any run: here the joiner after the hyphen skips the marker.
    assert prepare_quote("a-b").pattern.search(
        "a-\ue000b", _match._Projection.of("a-\ue000b"), 0
    ) == (0, 4, False)


def test_a_line_break_hyphen_on_both_sides_reads_joined() -> None:
    assert _span(find_quote("recog-\nnised", "recog-\nnised")) == (0, 12, "joined")


def test_a_lone_joiner_stays_in_the_skeleton() -> None:
    pattern = prepare_quote("recog-\nnised well-known").pattern

    # Only the runs around the two hyphens are read in Python; every other
    # joiner is an optional marker in the compiled skeleton.
    assert pattern.gaps == ("joj", "jkj")
    assert pattern.skeleton.groups == 2


# --- hyphens after the last letter --------------------------------------------------------


def test_a_trailing_hyphen_reads_one_source_hyphen() -> None:
    assert _span(find_quote("well--x" + _ELSEWHERE, "well-")) == (0, 5, "joined")


def test_a_trailing_hyphen_reads_a_line_break_hyphen_kept() -> None:
    assert _span(find_quote("well-\nknown", "well-")) == (0, 5, "kept")


def test_a_trailing_hyphen_needs_a_source_hyphen() -> None:
    assert find_quote("well done" + _ELSEWHERE, "well-") is None


# --- quotes of hyphens only ---------------------------------------------------------------


def test_a_hyphen_only_quote_finds_the_first_long_enough_run() -> None:
    assert _span(find_quote("a b, c--d" + _ELSEWHERE, "--")) == (6, 8, "joined")
    assert find_quote("recog-\nnised", "--") is None


def test_a_hyphen_only_quote_reads_a_line_break_hyphen_kept() -> None:
    assert _span(find_quote("recog-\nnised", "-")) == (5, 6, "kept")


def test_a_hyphen_only_quote_reads_only_its_run() -> None:
    # Joining the marker would leave the third hyphen to read "x", which is
    # not a hyphen, so the marker is read as the second hyphen instead.
    assert prepare_quote("---").pattern.search(
        "-\ue000-x", _match._Projection.of("-\ue000-x"), 0
    ) == (0, 3, True)
