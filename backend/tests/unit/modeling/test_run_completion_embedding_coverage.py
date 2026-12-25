"""Unit tests for ``embedding_ann_coverage_counts`` (the run-counts coverage lift)."""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.runs.run_completion import (
    candidate_frontier_coverage_counts,
    embedding_ann_coverage_counts,
)


def test_partial_coverage_reports_blind_count() -> None:
    counts = embedding_ann_coverage_counts(
        {
            "probabilistic": {
                "embedding_ann_total_entities": 100,
                "embedding_ann_embedded_entities": 89,
            }
        }
    )
    assert counts == {
        "embedding_ann_total_entities": 100,
        "embedding_ann_embedded_entities": 89,
        "embedding_ann_blind_entities": 11,
    }


def test_full_coverage_reports_zero_blind() -> None:
    counts = embedding_ann_coverage_counts(
        {
            "probabilistic": {
                "embedding_ann_total_entities": 42,
                "embedding_ann_embedded_entities": 42,
            }
        }
    )
    assert counts["embedding_ann_blind_entities"] == 0


def test_absent_ann_lane_is_all_zero_not_misleading() -> None:
    # No embedding lane ran (no ANN blocking): the keys are absent from the
    # probabilistic stats. Blind must read 0 (nothing was blind), never a
    # spurious nonzero from a missing-key default.
    assert embedding_ann_coverage_counts({"probabilistic": {}}) == {
        "embedding_ann_total_entities": 0,
        "embedding_ann_embedded_entities": 0,
        "embedding_ann_blind_entities": 0,
    }
    assert embedding_ann_coverage_counts({}) == {
        "embedding_ann_total_entities": 0,
        "embedding_ann_embedded_entities": 0,
        "embedding_ann_blind_entities": 0,
    }


def test_embedded_exceeding_total_clamps_blind_to_zero() -> None:
    # Defensive: stale-stat skew (embedded counted across a wider scope than
    # total) must never produce a negative blind count.
    counts = embedding_ann_coverage_counts(
        {"probabilistic": {"embedding_ann_total_entities": 5, "embedding_ann_embedded_entities": 8}}
    )
    assert counts["embedding_ann_blind_entities"] == 0


def test_frontier_counts_preserve_effective_reservoir_ceiling() -> None:
    counts = candidate_frontier_coverage_counts(
        {
            "probabilistic": {
                "candidate_pairs_truncated": False,
                "blocking_shards_truncated": 0,
                "saturated_entities": 7,
                "embedding_safety_cap": 64,
                "embedding_reservoir_ceiling": 64,
            }
        }
    )

    assert counts["embedding_safety_cap"] == 64
    assert counts["embedding_reservoir_ceiling"] == 64
