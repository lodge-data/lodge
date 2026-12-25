"""Blocking rules and candidate pair generation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from lodge_linkage import BlockTooLargeError, block_on, candidate_pairs

RECORDS = {
    "a1": {"surname": "Smith", "postcode": "53703", "source": "a"},
    "a2": {"surname": "Smyth", "postcode": "53703", "source": "a"},
    "b1": {"surname": "smith ", "postcode": "10001", "source": "b"},
    "b2": {"surname": "", "postcode": "53703", "source": "b"},
}


def test_exact_field_blocking_normalizes_values() -> None:
    assert candidate_pairs(RECORDS, [block_on("surname")]) == [("a1", "b1")]


def test_blank_values_get_no_key() -> None:
    pairs = candidate_pairs(RECORDS, [block_on("surname", prefix=2)])
    assert ("a1", "b2") not in pairs
    assert pairs == [("a1", "a2"), ("a1", "b1"), ("a2", "b1")]


def test_rules_union_and_each_pair_appears_once() -> None:
    pairs = candidate_pairs(RECORDS, [block_on("postcode"), block_on("surname", prefix=2)])
    assert len(pairs) == len(set(pairs))
    assert pairs == [("a1", "a2"), ("a1", "b1"), ("a1", "b2"), ("a2", "b1"), ("a2", "b2")]


def test_group_of_keeps_only_cross_source_pairs() -> None:
    pairs = candidate_pairs(
        RECORDS, [block_on("postcode")], group_of=lambda key: RECORDS[key]["source"]
    )
    assert pairs == [("a1", "b2"), ("a2", "b2")]


def test_custom_rules_are_plain_callables() -> None:
    def first_letter(record: Mapping[str, Any]) -> list[str]:
        surname = record.get("surname", "").strip().lower()
        return [surname[0]] if surname else []

    assert candidate_pairs(RECORDS, [first_letter]) == [("a1", "a2"), ("a1", "b1"), ("a2", "b1")]


def test_an_oversized_block_raises_instead_of_dropping() -> None:
    with pytest.raises(BlockTooLargeError, match="53703"):
        candidate_pairs(RECORDS, [block_on("postcode")], max_block_size=2)


def test_rule_validation() -> None:
    with pytest.raises(ValueError):
        block_on()
    with pytest.raises(ValueError):
        block_on("surname", prefix=0)
    with pytest.raises(ValueError):
        candidate_pairs(RECORDS, [])
