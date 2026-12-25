"""EM and, above all, where u comes from."""

from __future__ import annotations

import pytest

from lodge_linkage import (
    LEVEL_MISSING,
    MATCH,
    Comparison,
    estimate_u_from_random_pairs,
    fit_em,
    link,
    match_probability,
)
from lodge_linkage.model import initial_model, match_weight_bits


def test_two_clean_clusters_separate() -> None:
    model = fit_em([(0, 0, 0)] * 20 + [(2, 2, 2)] * 20, width=3)
    assert match_probability((0, 0, 0), model) > 0.95
    assert match_probability((2, 2, 2), model) < 0.05


def test_empty_input_returns_the_seed() -> None:
    assert fit_em([], width=2) == initial_model(2)


def test_a_blank_field_carries_no_evidence() -> None:
    model = fit_em([(0, 0), (2, 2), (0, 0), (2, 2), (2, 1)], width=2)
    with_blank = match_probability((0, LEVEL_MISSING), model)
    assert match_probability((0, 2), model) < with_blank < match_probability((0, 0), model)


def test_weight_is_positive_for_agreement_and_negative_for_disagreement() -> None:
    model = fit_em([(0, 0)] * 10 + [(2, 2)] * 10, width=2)
    assert match_weight_bits((0, 0), model) > 0 > match_weight_bits((2, 2), model)


class TestUComesFromRandomPairs:
    """Pins the failure the library exists to avoid. Do not 'simplify' it away."""

    def test_candidate_only_em_merges_everything(self) -> None:
        """The broken behaviour, asserted: EM on blocked candidates alone sees
        one all-agreeing cluster and calls every pair a match."""
        model = fit_em([(0, 0, 0)] * 50, width=3)
        assert match_probability((0, 0, 0), model) >= 0.99

    def test_a_shared_value_is_worth_nothing_when_everyone_shares_it(self) -> None:
        records = {f"p{i}": {"name": "Jane Smith", "team": "Lakeside"} for i in range(40)}
        keys = list(records)
        pairs = [(a, b) for i, a in enumerate(keys) for b in keys[i + 1 :]]
        result = link(records, pairs, [Comparison("name"), Comparison("team")])
        assert result.u_from_random_pairs
        assert not result.matches, "identical records in an all-identical corpus must not merge"

    def test_rare_agreement_still_matches(self) -> None:
        records = {f"d{i}": {"name": "Odalys Vennebrook", "team": "Lakeside"} for i in range(4)}
        records.update(
            {f"o{i}": {"name": f"Person Number{i}", "team": f"Team{i}"} for i in range(40)}
        )
        dups = [f"d{i}" for i in range(4)]
        pairs = [(a, b) for i, a in enumerate(dups) for b in dups[i + 1 :]]
        result = link(records, pairs, [Comparison("name"), Comparison("team")])
        assert {d.outcome for d in result.decisions} == {MATCH}

    def test_u_ignores_the_candidate_pairs(self) -> None:
        """u is a property of the population, so it must not move when the
        candidate set does."""
        records = [{"name": f"n{i % 7}"} for i in range(60)]
        comparisons = [Comparison("name")]
        assert estimate_u_from_random_pairs(records, comparisons) == estimate_u_from_random_pairs(
            list(records), comparisons
        )

    def test_a_field_blank_everywhere_keeps_the_prior(self) -> None:
        records = [{"name": f"n{i}"} for i in range(40)]
        u = estimate_u_from_random_pairs(records, [Comparison("name"), Comparison("email")])
        assert u is not None
        assert sum(u[0]) == pytest.approx(1.0, abs=1e-3)
        assert u[1] == initial_model(2).u[1]

    def test_too_few_records_declines(self) -> None:
        records = [{"name": f"n{i}"} for i in range(5)]
        assert estimate_u_from_random_pairs(records, [Comparison("name")]) is None

    def test_the_sample_is_reproducible(self) -> None:
        records = [{"name": f"n{i % 11}", "team": f"t{i % 3}"} for i in range(80)]
        comparisons = [Comparison("name"), Comparison("team")]
        first = estimate_u_from_random_pairs(records, comparisons)
        assert first == estimate_u_from_random_pairs(records, comparisons)
        assert first != estimate_u_from_random_pairs(records, comparisons, seed=1)


def test_a_rare_blocking_field_does_not_collapse_em() -> None:
    """FEBRL4 in miniature. Blocking on a field that almost never agrees by
    chance fills the candidates with non-matches that share only that field.
    If the random-pair sample never saw it agree, u must not claim agreement
    is impossible, or EM drags every candidate into the match class."""
    import random

    rng = random.Random(7)
    records: dict[str, dict[str, str]] = {}
    for i in range(3_000):
        records[f"r{i}"] = {
            "name": f"given{i} family{i}",
            "city": f"city{rng.randrange(400)}",
            "dob": f"d{rng.randrange(40_000)}",
        }
    for i in range(150):
        original = records[f"r{i}"]
        records[f"dup{i}"] = dict(original)
    by_dob: dict[str, list[str]] = {}
    for key, record in records.items():
        by_dob.setdefault(record["dob"], []).append(key)
    pairs = [
        (members[a], members[b])
        for members in by_dob.values()
        for a in range(len(members))
        for b in range(a + 1, len(members))
    ]
    duplicates = {(f"r{i}", f"dup{i}") for i in range(150)}
    comparisons = [Comparison("name"), Comparison("city"), Comparison("dob", close_threshold=None)]

    result = link(records, pairs, comparisons)

    false_matches = [d for d in result.matches if (d.left, d.right) not in duplicates]
    assert not false_matches, f"{len(false_matches)} chance birthday collisions matched"
    assert result.model.lambda_ < 0.9
    assert {(d.left, d.right) for d in result.matches} == duplicates


@pytest.mark.parametrize("share", [0.0, -0.1, 1.5])
def test_candidate_share_outside_zero_to_one_is_refused(share: float) -> None:
    u = initial_model(1).u
    with pytest.raises(ValueError, match="candidate_share must be in"):
        fit_em([(0,)], width=1, u_fixed=u, candidate_share=share)


def test_candidate_share_without_a_population_u_is_refused() -> None:
    with pytest.raises(ValueError, match="needs u_fixed"):
        fit_em([(0,)], width=1, candidate_share=0.5)
