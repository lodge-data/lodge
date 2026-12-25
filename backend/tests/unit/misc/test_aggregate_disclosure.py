"""Attack cases for the actual benchmark disclosure decision."""

from decimal import Decimal

import pytest

from backend.modules.permissions.data_access.aggregate_privacy import (
    Contribution,
    DisclosureHistory,
    DisclosureRefused,
    PrivacyPolicy,
    decide_release,
    unit_commitment,
)


def policy(operation="avg", minimum=2, changed=2, maximum=1, dominance="1"):
    return PrivacyPolicy(
        operation, minimum, maximum, Decimal(dominance), changed, (Decimal(0), Decimal(100))
    )


def rows(values, group=()):
    return [Contribution(str(unit), group, value) for unit, value in values.items()]


def test_average_is_bounded_and_private_evidence_keeps_complete_contributions():
    decision = decide_release(rows({"a": -5, "b": 20, "c": 500}), policy(), DisclosureHistory())
    assert decision.cells[0].value == "40"
    assert decision.cells[0].unit_values == {"a": ("0",), "b": ("20",), "c": ("100",)}


def test_count_counts_contributions_with_distinct_unit_threshold():
    assert not decide_release(rows({"a": 10}), policy("count"), DisclosureHistory()).cells
    result = decide_release(rows({"a": None, "b": None}), policy("count"), DisclosureHistory())
    assert result.cells[0].value == 2


def test_contribution_cap_cannot_be_evaded_across_sources():
    with pytest.raises(DisclosureRefused, match="contribution limit"):
        decide_release(
            [Contribution("a", (), 5), Contribution("a", (), 6)], policy(), DisclosureHistory()
        )


def test_person_cannot_appear_in_multiple_cells():
    with pytest.raises(DisclosureRefused, match="one approved result group"):
        decide_release(
            [Contribution("a", ("x",), 5), Contribution("a", ("y",), 6)],
            policy(),
            DisclosureHistory(),
        )


def test_dominant_person_suppresses_large_group():
    assert not decide_release(
        rows({"a": 100, "b": 1, "c": 1}), policy(dominance="0.6"), DisclosureHistory()
    ).cells


@pytest.mark.parametrize("operation", ["min", "max"])
def test_unique_extreme_is_not_released(operation):
    assert not decide_release(
        rows({"a": 1, "b": 2, "c": 3}), policy(operation), DisclosureHistory()
    ).cells
    assert (
        decide_release(rows({"a": 2, "b": 2}), policy(operation), DisclosureHistory())
        .cells[0]
        .value
        == "2"
    )


def test_one_suppressed_group_has_complementary_suppression():
    contributions = [*rows({"a": 10}, ("small",)), *rows({"b": 10, "c": 10}, ("large",))]
    assert not decide_release(contributions, policy(), DisclosureHistory()).cells


def test_cross_rule_difference_cannot_isolate_one_person():
    previous = decide_release(rows(dict.fromkeys("abcd", 10)), policy(), DisclosureHistory())
    with pytest.raises(DisclosureRefused, match="small group"):
        decide_release(rows(dict.fromkeys("abc", 10)), policy(), DisclosureHistory(previous.cells))


def test_multiple_overlaps_are_checked_together_not_only_pairwise():
    first = decide_release(rows(dict.fromkeys("abcdef", 10)), policy(), DisclosureHistory())
    second = decide_release(
        rows(dict.fromkeys("abcd", 10)), policy(), DisclosureHistory(first.cells)
    )
    # Every pair has at least two people in each nonempty difference, but the
    # combined signatures separate a,b,c,d into individual people.
    with pytest.raises(DisclosureRefused, match="small group"):
        decide_release(
            rows(dict.fromkeys("abce", 10)),
            policy(),
            DisclosureHistory((*first.cells, *second.cells)),
        )


def test_repeated_release_requires_enough_changed_people_and_preserves_history():
    original = decide_release(rows(dict.fromkeys("abcd", 10)), policy(), DisclosureHistory())
    with pytest.raises(DisclosureRefused, match="Too few"):
        decide_release(
            rows({"a": 11, "b": 10, "c": 10, "d": 10}), policy(), DisclosureHistory(original.cells)
        )
    changed = decide_release(
        rows({"a": 11, "b": 11, "c": 10, "d": 10}), policy(), DisclosureHistory(original.cells)
    )
    assert changed.changes == (frozenset("ab"),)
    with pytest.raises(DisclosureRefused, match="small group"):
        decide_release(
            rows({"a": 12, "b": 11, "c": 11, "d": 10}),
            policy(),
            DisclosureHistory((*original.cells, *changed.cells), changed.changes),
        )


def test_exact_replay_is_allowed_and_higher_historical_threshold_survives():
    original = decide_release(
        rows(dict.fromkeys("abcdef", 10)), policy(minimum=3), DisclosureHistory()
    )
    replay = decide_release(
        rows(dict.fromkeys("abcdef", 10)), policy(), DisclosureHistory(original.cells)
    )
    assert replay.cells[0].value == original.cells[0].value
    with pytest.raises(DisclosureRefused):
        decide_release(rows(dict.fromkeys("ab", 10)), policy(), DisclosureHistory(original.cells))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, None, "n/a"])
def test_invalid_numeric_input_fails_closed(value):
    with pytest.raises(DisclosureRefused):
        decide_release(rows({"a": value, "b": 10}), policy(), DisclosureHistory())


def test_unit_commitments_preserve_type_and_project_key():
    assert unit_commitment(b"project1", 1) != unit_commitment(b"project1", "1")
    assert unit_commitment(b"project1", "same") != unit_commitment(b"project2", "same")
    assert unit_commitment(b"project1", "same") == unit_commitment(b"project1", "same")
