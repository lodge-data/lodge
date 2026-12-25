"""Comparison vectors, typo detection and comparison validation."""

from __future__ import annotations

import pytest

from lodge_linkage import LEVEL_CLOSE, LEVEL_DISAGREE, LEVEL_EXACT, LEVEL_MISSING, Comparison
from lodge_linkage.comparisons import (
    bounded_edit_distance,
    compare_pair,
    distinct_by_mismatch,
    is_abbreviation,
    is_spelling_variant,
    near_miss_comparison,
    normalize,
    required_fields_agree,
)

ABBREVIATED_FORMS = [
    ("Illinois State Univ.", "Illinois State University"),
    ("Wofford", "Wofford College"),
    ("Florida State", "Florida State University"),
    ("Western Carolina", "Western Carolina University"),
    ("Southern Utah Univ.", "Southern Utah University"),
    ("Penn State", "Penn State Abington"),
    ("Alex", "Alex Dorviger"),
]
DIFFERENT_NAMES = [
    ("Ball State University", "Long Beach State University"),
    ("Illinois State University", "Idaho State University"),
    ("University of Georgia", "Georgia Southern University"),
    ("Seton Hall University", "Marshall University"),
]


def test_exact_close_and_disagree() -> None:
    comparisons = [Comparison("name", close_threshold=0.4)]
    assert compare_pair({"name": "Jane Smith"}, {"name": "jane  SMITH"}, comparisons) == (0,)
    assert compare_pair({"name": "Jane Smith"}, {"name": "Jane Smith Jones"}, comparisons) == (1,)
    assert compare_pair({"name": "Jane Smith"}, {"name": "Robert Jones"}, comparisons) == (2,)


def test_a_reordered_name_is_close_not_exact() -> None:
    assert compare_pair({"name": "Smith Jane"}, {"name": "Jane Smith"}, [Comparison("name")]) == (
        LEVEL_CLOSE,
    )


def test_blank_or_absent_is_missing() -> None:
    comparisons = [Comparison("team")]
    assert compare_pair({}, {"team": "X"}, comparisons) == (LEVEL_MISSING,)
    assert compare_pair({"team": " "}, {"team": None}, comparisons) == (LEVEL_MISSING,)


def test_identifiers_have_no_close_level() -> None:
    comparisons = [Comparison("id", close_threshold=None)]
    assert compare_pair({"id": "a b"}, {"id": "b a"}, comparisons) == (LEVEL_DISAGREE,)


@pytest.mark.parametrize(("split", "level"), [(False, LEVEL_DISAGREE), (True, LEVEL_CLOSE)])
def test_punctuation_splits_tokens_only_when_configured(split: bool, level: int) -> None:
    comparisons = [Comparison("name", split_on_punctuation=split)]
    assert compare_pair(
        {"name": "Taylor Alder Quinn"}, {"name": "Taylor Alder-Quinn"}, comparisons
    ) == (level,)


def test_required_fields_must_agree() -> None:
    comparisons = (Comparison("name", required=True), Comparison("team"))
    assert required_fields_agree((LEVEL_EXACT, LEVEL_DISAGREE), comparisons)
    assert required_fields_agree((LEVEL_CLOSE, LEVEL_DISAGREE), comparisons)
    assert not required_fields_agree((LEVEL_DISAGREE, LEVEL_EXACT), comparisons)
    assert not required_fields_agree((LEVEL_MISSING, LEVEL_EXACT), comparisons)


def test_comparison_validation() -> None:
    with pytest.raises(ValueError, match="field"):
        Comparison("")
    with pytest.raises(ValueError, match="required"):
        Comparison("name", required="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="distinct_on_mismatch"):
        Comparison("name", distinct_on_mismatch=True)


@pytest.mark.parametrize(
    ("left", "right", "limit", "expected"),
    [
        ("john", "jhon", 1, 1),
        ("varniger", "varninger", 1, 1),
        ("abc", "abc", 0, 0),
        ("abcdef", "abcxyz", 2, None),
        ("short", "much longer value", 3, None),
    ],
)
def test_bounded_edit_distance(left: str, right: str, limit: int, expected: int | None) -> None:
    assert bounded_edit_distance(left, right, limit) == expected


def test_spelling_variants() -> None:
    assert is_spelling_variant("nole vansen", "nole vanson")
    assert is_spelling_variant("theo varniger", "theo varninger")
    assert not is_spelling_variant("marin delacor", "maki delacor")
    # Short values never qualify, so codes and years stay exact.
    assert not is_spelling_variant("2025", "2026")


def test_only_a_distinct_on_mismatch_field_rules_a_pair_out() -> None:
    plain = Comparison("city")
    distinct = Comparison(
        "member_id", close_threshold=None, required=True, distinct_on_mismatch=True
    )
    comparisons = [plain, distinct]
    assert distinct_by_mismatch((LEVEL_DISAGREE, LEVEL_EXACT), comparisons) is None
    assert distinct_by_mismatch((LEVEL_EXACT, LEVEL_DISAGREE), comparisons) is distinct
    assert distinct_by_mismatch((LEVEL_EXACT, LEVEL_MISSING), comparisons) is None


def test_only_a_disagreeing_field_can_be_a_near_miss() -> None:
    """A typo-distance pair that already scored CLOSE is agreement, not a
    near miss, so it must not hold the pair back from a verdict."""
    comparisons = [Comparison("name", close_threshold=0.3)]
    left, right = {"name": "Nole Vansen"}, {"name": "Nole Vanson"}
    assert compare_pair(left, right, comparisons) == (LEVEL_CLOSE,)
    assert near_miss_comparison(left, right, (LEVEL_CLOSE,), comparisons) is None
    assert near_miss_comparison(left, right, (LEVEL_DISAGREE,), comparisons) is comparisons[0]


@pytest.mark.parametrize(("left", "right"), ABBREVIATED_FORMS)
def test_an_abbreviated_form_is_contained_either_way_round(left: str, right: str) -> None:
    assert is_abbreviation(normalize(left), normalize(right))
    assert is_abbreviation(normalize(right), normalize(left))


@pytest.mark.parametrize(("left", "right"), DIFFERENT_NAMES)
def test_a_token_without_a_counterpart_is_not_an_abbreviation(left: str, right: str) -> None:
    assert not is_abbreviation(normalize(left), normalize(right))


def test_abbreviation_prefixes_need_three_characters() -> None:
    assert is_abbreviation("univ", "university")
    assert not is_abbreviation("st", "state")
    assert not is_abbreviation("of georgia", "oftentimes georgia")
    assert not is_abbreviation("florida state", "fla state")


def test_each_token_claims_a_distinct_counterpart() -> None:
    # "uni" must leave "university" to "univ", which nothing else can take.
    assert is_abbreviation("uni univ", "university unit")
    assert not is_abbreviation("uni univ", "university")
    assert not is_abbreviation("state state", "state university")


def test_short_tokens_still_count_when_they_match_exactly() -> None:
    assert is_abbreviation("university of georgia", "university of georgia tech")
    assert is_abbreviation("u of ga", "u of ga athletics")


def test_values_without_word_tokens_are_never_abbreviations() -> None:
    assert not is_abbreviation("-", "--")
    assert not is_abbreviation("...", "wofford")


def test_equal_token_counts_try_both_sides() -> None:
    assert is_abbreviation("illinois state univ", "illinois state university")
    assert is_abbreviation("illinois state university", "illinois state univ")


@pytest.mark.parametrize(
    ("left", "right", "near_miss"),
    [(*pair, True) for pair in ABBREVIATED_FORMS] + [(*pair, False) for pair in DIFFERENT_NAMES],
)
def test_only_an_abbreviated_name_is_a_near_miss(left: str, right: str, near_miss: bool) -> None:
    comparisons = [Comparison("name", split_on_punctuation=True)]
    vector = compare_pair({"name": left}, {"name": right}, comparisons)
    assert vector == (LEVEL_DISAGREE,)
    found = near_miss_comparison({"name": left}, {"name": right}, vector, comparisons)
    assert (found is comparisons[0]) is near_miss


def test_an_abbreviated_identifier_is_never_a_near_miss() -> None:
    comparisons = [Comparison("code", close_threshold=None)]
    left, right = {"code": "ABC 123"}, {"code": "ABC 1234"}
    vector = compare_pair(left, right, comparisons)
    assert vector == (LEVEL_DISAGREE,)
    assert near_miss_comparison(left, right, vector, comparisons) is None
