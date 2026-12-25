"""Which characters normalise together, and which search path a quote takes."""

from __future__ import annotations

import unicodedata

import pytest

from lodge_verbatim import QuoteSearcher, _match, find_quote, normalize_quote_text


def _refuse(*_: object) -> None:
    raise AssertionError("this path must not run")


# --- clusters ---------------------------------------------------------------------------


def test_a_decomposed_accent_does_not_swallow_the_letters_after_it() -> None:
    source = "éжж x"

    normalized = normalize_quote_text(source)

    assert normalized.text == "éжж x"
    assert normalized.source_end == (2, 3, 4, 5, 6)


def test_a_match_ends_after_its_last_mark_not_after_the_next_word() -> None:
    source = "résumé—été"

    match = find_quote(source, "résumé")

    assert match is not None
    assert source[match.start : match.end] == "résumé"


def test_a_vowel_sign_that_composes_joins_its_cluster() -> None:
    # Tamil E then AA canonically composes to O, although AA is not a mark.
    decomposed = "டொ"
    composed = "டொ"

    assert normalize_quote_text(decomposed).text == composed
    assert find_quote(f"<{decomposed}>", composed) is not None


def test_a_vowel_sign_that_cannot_compose_stays_its_own_character() -> None:
    # AA directly after a consonant has no composition, so it keeps its own span.
    normalized = normalize_quote_text("டா")

    assert normalized.text == "டா"
    assert normalized.source_end == (1, 2)


def test_a_starter_that_decomposes_to_marks_reorders_with_the_marks_before_it() -> None:
    # U+0F73 is a starter whose decomposition is two marks that sort before
    # U+0F74, so the canonically equivalent spelling must still match.
    source = "ཀཱིུ"
    equivalent = "ཀཱིུ"

    assert find_quote(source, equivalent) is not None


def test_hangul_final_consonants_compose_onto_a_syllable() -> None:
    syllable = "한"
    jamo = unicodedata.normalize("NFD", syllable)

    normalized = normalize_quote_text(jamo)

    assert normalized.text == syllable
    assert normalized.source_end == (3,)


@pytest.fixture(scope="module")
def scanned_starters() -> frozenset[str]:
    return _match._scan_composing_starters()


def test_the_starter_table_covers_the_running_unicode_database(
    scanned_starters: frozenset[str],
) -> None:
    current = _match._composing_starters(unicodedata.unidata_version)

    assert scanned_starters <= current


def test_the_scan_finds_both_kinds_of_composing_starter(
    scanned_starters: frozenset[str],
) -> None:
    # TIBETAN VOWEL SIGN II is a starter whose decomposition begins with a
    # combining mark. KANNADA LENGTH MARK is the starter half of a pair that
    # composes, as in KANNADA VOWEL SIGN II.
    assert {"\u0f73", "\u0cd5"} <= scanned_starters


def test_a_database_no_newer_than_the_table_uses_the_table() -> None:
    table_version = ".".join(str(part) for part in _match._COMPOSING_STARTERS_VERSION)

    assert _match._composing_starters(table_version) is _match._COMPOSING_STARTER_TABLE


def test_a_newer_database_is_scanned(scanned_starters: frozenset[str]) -> None:
    assert _match._composing_starters("99.0.0") == scanned_starters


def test_plain_runs_are_copied_without_clustering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_match, "_cluster_end", _refuse)

    normalized = normalize_quote_text("Plain,текст")

    assert normalized.text == "Plain,текст"
    assert normalized.source_index == tuple(range(11))
    assert normalized.source_end == tuple(range(1, 12))


# --- search paths -----------------------------------------------------------------------


def test_a_quote_without_line_break_hyphens_is_found_by_substring_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_match, "_find_pattern", _refuse)
    source = "Revenue was $4.25 million, then $4.2 million."

    match = QuoteSearcher(source).find("$4.2 million")

    assert match is not None
    assert source[match.start : match.end] == "$4.2 million"
    assert match.hyphenation == "joined"


def test_a_source_line_break_hyphen_takes_the_pattern_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_match, "_find_literal", _refuse)

    match = QuoteSearcher("a well-\nknown result").find("well-known")

    assert match is not None
    assert match.hyphenation == "kept"


def test_a_quote_line_break_hyphen_takes_the_pattern_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_match, "_find_literal", _refuse)

    match = QuoteSearcher("a well-known result").find("well-\nknown")

    assert match is not None
    assert match.hyphenation == "joined"


def test_one_searcher_reports_its_line_break_hyphens_for_every_quote() -> None:
    searcher = QuoteSearcher("a recog-\nnised and plain result")

    assert searcher.find("plain result") is not None
    assert searcher.find("recognised") is not None
    assert searcher.find("recog-nised") is not None
