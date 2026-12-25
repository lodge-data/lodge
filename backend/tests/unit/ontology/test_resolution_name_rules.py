"""Unit tests for approved resolution name rules."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[4]


def _load(module_name: str, relative: str):
    """Load a leaf module without importing the backend package graph."""

    spec = importlib.util.spec_from_file_location(module_name, _ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


name_rule_sql = _load(
    "name_rule_sql",
    "backend/modules/ontology/identity_resolution/name_rules/name_rule_sql.py",
)


class TestNormalization:
    """The rule and the blocking lane must agree on what a name group IS."""

    def test_sql_matches_the_expression_name_blocking_uses(self) -> None:
        # Blocking groups on this exact expression. If the two ever diverge, a
        # rule silently stops matching its own group and the pairs quietly go
        # back to the adjudicator with nothing raised.
        assert name_rule_sql.normalized_name_sql("e.canonical_name") == (
            "btrim(regexp_replace(lower(e.canonical_name), '[^a-z0-9]+', ' ', 'g'))"
        )

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("CIA", "cia"),
            ("Central Intelligence Agency", "central intelligence agency"),
            ("U.S. Embassy", "u s embassy"),
            ("  JM/WAVE  ", "jm wave"),
            ("FBI\t\nfield office", "fbi field office"),
        ],
    )
    def test_python_mirror_matches_sql_semantics(self, raw: str, expected: str) -> None:
        assert name_rule_sql.normalize_name(raw) == expected

    def test_punctuation_only_names_normalize_to_empty(self) -> None:
        # The store refuses these: a rule on an empty normalized name would
        # match every punctuation-only record and merge an arbitrary set.
        assert name_rule_sql.normalize_name("!!!") == ""
        assert name_rule_sql.normalize_name("   ") == ""


class TestSpanningLinkArithmetic:
    """A rule costs N-1 links, not N*(N-1)/2 comparisons."""

    @pytest.mark.parametrize(
        ("group_size", "pairwise", "spanning"),
        [(2, 1, 1), (10, 45, 9), (200, 19_900, 199), (363, 65_703, 362)],
    )
    def test_group_arithmetic(self, group_size: int, pairwise: int, spanning: int) -> None:
        assert group_size * (group_size - 1) // 2 == pairwise
        assert group_size - 1 == spanning

    def test_cost_grows_faster_than_frequency(self) -> None:
        """Why the report ranks by pairs, not by frequency.

        A name on 200 records is 10x as frequent as one on 20, but costs over
        100x as many comparisons. Ranking by count would order the expensive
        groups wrongly, which is the whole reason the report sorts on pairs.
        """

        big, small = 200, 20
        frequency_ratio = big / small
        cost_ratio = (big * (big - 1) // 2) / (small * (small - 1) // 2)
        assert cost_ratio > frequency_ratio
        assert cost_ratio == pytest.approx(104.7, abs=0.1)
