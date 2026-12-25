"""Tail-only decisions: the middle stays undecided."""

from __future__ import annotations

import pytest

from lodge_linkage import (
    MATCH,
    NON_MATCH,
    UNDECIDED,
    Comparison,
    Thresholds,
    block_on,
    candidate_pairs,
    link,
    linker,
)


def _roster() -> dict[str, dict[str, str]]:
    records = {f"d{i}": {"name": "Odalys Vennebrook", "team": "Lakeside"} for i in range(3)}
    records.update(
        {
            "t0": {"name": "Pell Arunda", "team": "Harbor"},
            "t1": {"name": "Corvin Tesh", "team": "Harbor"},
            "k0": {"name": "Alex Dorviger", "team": "Ridge"},
            "k1": {"name": "Alex Dorvinger", "team": "Ridge"},
        }
    )
    records.update({f"o{i}": {"name": f"Person Number{i}", "team": f"Team{i}"} for i in range(40)})
    return records


class TestThresholds:
    def test_a_coin_flip_band_is_refused(self) -> None:
        with pytest.raises(ValueError, match="uncertain band"):
            Thresholds(match=0.51, non_match=0.49)

    def test_inverted_thresholds_are_refused(self) -> None:
        with pytest.raises(ValueError, match="non_match"):
            Thresholds(match=0.2, non_match=0.9)

    def test_the_widest_legal_band(self) -> None:
        Thresholds(match=0.75, non_match=0.25)


class TestOutcomes:
    def test_only_three_outcomes_ever(self) -> None:
        records = _roster()
        pairs = candidate_pairs(records, [block_on("team")])
        result = link(records, pairs, [Comparison("name"), Comparison("team")])
        assert {d.outcome for d in result.decisions} <= {MATCH, NON_MATCH, UNDECIDED}
        assert len(result.decisions) == len(pairs)

    def test_the_middle_band_is_undecided(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.5)
        records = _roster()
        result = link(records, [("t0", "t1")], [Comparison("name"), Comparison("team")])
        assert result.decisions[0].outcome == UNDECIDED

    def test_a_required_field_blocks_a_confident_match(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 1.0)
        records = _roster()
        comparisons = [Comparison("name", required=True), Comparison("team")]
        result = link(records, [("t0", "t1"), ("d0", "d1")], comparisons)
        assert [d.outcome for d in result.decisions] == [UNDECIDED, MATCH]

    def test_distinct_on_mismatch_decides_from_the_middle(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.5)
        records = _roster()
        comparisons = [
            Comparison("name", required=True, distinct_on_mismatch=True),
            Comparison("team"),
        ]
        (decision,) = link(records, [("t0", "t1")], comparisons).decisions
        assert decision.outcome == NON_MATCH
        assert decision.mismatch_field == "name"

    def test_a_typo_is_never_a_non_match(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.0)
        records = _roster()
        comparisons = [
            Comparison("name", required=True, distinct_on_mismatch=True),
            Comparison("team"),
        ]
        (decision,) = link(records, [("k0", "k1")], comparisons).decisions
        assert decision.outcome == UNDECIDED
        assert decision.near_miss_field == "name"

    @pytest.mark.parametrize(
        ("left", "right"),
        [
            ("Illinois State Univ.", "Illinois State University"),
            ("Wofford", "Wofford College"),
            ("Penn State", "Penn State Abington"),
        ],
    )
    def test_an_abbreviated_name_is_never_a_non_match(
        self, monkeypatch: pytest.MonkeyPatch, left: str, right: str
    ) -> None:
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.0)
        records = {"a": {"name": left, "state": "IL"}, "b": {"name": right}}
        comparisons = [
            Comparison("name", required=True, split_on_punctuation=True, distinct_on_mismatch=True),
            Comparison("state"),
        ]
        (decision,) = link(records, [("a", "b")], comparisons).decisions
        assert decision.vector == (2, -1)
        assert decision.outcome == UNDECIDED
        assert decision.near_miss_field == "name"

    def test_a_different_name_with_shared_words_is_a_non_match(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.0)
        records = {
            "a": {"name": "University of Georgia"},
            "b": {"name": "Georgia Southern University"},
        }
        comparisons = [Comparison("name", required=True, split_on_punctuation=True)]
        (decision,) = link(records, [("a", "b")], comparisons).decisions
        assert decision.outcome == NON_MATCH
        assert decision.near_miss_field is None

    def test_no_disagreement_is_never_a_non_match(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Shared values that are common in the corpus lower the probability,
        but they are not evidence the records differ."""
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.0)
        records = {"a": {"name": "Remy Halvard", "team": "Ridge"}, "b": {"name": "Remy Halvard"}}
        (decision,) = link(
            records, [("a", "b")], [Comparison("name"), Comparison("team")]
        ).decisions
        assert decision.vector == (0, -1)
        assert decision.outcome == UNDECIDED

    def test_obvious_duplicates_match_and_strangers_do_not(self) -> None:
        records = _roster()
        dups = [("d0", "d1"), ("d0", "d2"), ("d1", "d2")]
        strangers = [("d0", "o1"), ("d1", "o2")]
        result = link(records, dups + strangers, [Comparison("name"), Comparison("team")])
        outcomes = [d.outcome for d in result.decisions]
        assert outcomes[:3] == [MATCH] * 3
        assert outcomes[3:] == [NON_MATCH] * 2


class TestInputs:
    def test_unknown_record_is_an_error(self) -> None:
        with pytest.raises(KeyError, match="missing"):
            link({"a": {"name": "x"}}, [("a", "missing")], [Comparison("name")])

    def test_no_comparisons_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="comparison"):
            link({"a": {}, "b": {}}, [("a", "b")], [])

    def test_a_small_population_reports_that_u_was_not_sampled(self) -> None:
        records = {"a": {"name": "x"}, "b": {"name": "x"}}
        result = link(records, [("a", "b")], [Comparison("name")])
        assert not result.u_from_random_pairs

    def test_a_small_population_never_merges_on_one_agreeing_pair(self) -> None:
        """Without a sampled u, EM starts from the pessimistic prior, and a
        single agreeing pair is not enough to clear the 0.99 match tail."""
        records = {"a": {"name": "x"}, "b": {"name": "x"}}
        (decision,) = link(records, [("a", "b")], [Comparison("name")]).decisions
        assert decision.outcome == UNDECIDED

    def test_no_pairs_returns_the_seed_model(self) -> None:
        result = link({"a": {"name": "x"}}, [], [Comparison("name")])
        assert result.decisions == ()


def test_comparable_pairs_sets_the_blocking_share() -> None:
    """Two-source linkage chooses its candidates from a * b pairs, not from
    every pair of the combined records, and the posterior must use that."""
    records = {f"r{i}": {"name": f"given{i} family{i}"} for i in range(40)}
    pairs = [("r0", "r1"), ("r2", "r3")]
    comparisons = [Comparison("name")]
    dedup = link(records, pairs, comparisons)
    cross = link(records, pairs, comparisons, comparable_pairs=400)
    assert dedup.model.candidate_share == pytest.approx(len(pairs) / (40 * 39 // 2))
    assert cross.model.candidate_share == pytest.approx(len(pairs) / 400)


def test_comparable_pairs_cannot_be_fewer_than_the_pairs() -> None:
    records = {f"r{i}": {"name": f"n{i}"} for i in range(4)}
    with pytest.raises(ValueError, match="comparable_pairs"):
        link(records, [("r0", "r1"), ("r2", "r3")], [Comparison("name")], comparable_pairs=1)
