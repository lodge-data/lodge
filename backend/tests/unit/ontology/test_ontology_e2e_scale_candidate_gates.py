from typing import Any

from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_resolution_candidate_truncation() -> None:
    failures = gate_failures(
        audit=_passing_audit(),
        resolution=[
            {
                "entity_type": STRESS_AUTHOR,
                "status": "completed",
                "graph_revision_id": None,
                "activated_revision_id": None,
                "counts": {},
                "candidate_summary": {
                    "hard_identifier": {"candidate_pairs_truncated": True},
                    "composite_key": {"candidate_pairs_truncated": True},
                    "probabilistic": {"candidate_pairs_truncated": True},
                },
            }
        ],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        f"{STRESS_AUTHOR} hard_identifier candidate pairs were truncated",
        f"{STRESS_AUTHOR} composite_key candidate pairs were truncated",
        f"{STRESS_AUTHOR} probabilistic candidate pairs were truncated",
    ]


def test_e2e_scale_harness_reports_unbounded_resolution_candidate_storage() -> None:
    failures = gate_failures(
        audit=_passing_audit(),
        resolution=[
            {
                "entity_type": STRESS_AUTHOR,
                "status": "completed",
                "graph_revision_id": None,
                "activated_revision_id": None,
                "counts": {
                    "candidates_stored": 25,
                    "review_samples_stored": 3,
                },
                "candidate_summary": {"candidate_storage": {"retained": 24}},
            }
        ],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        f"{STRESS_AUTHOR} resolution stored 25 candidate(s), "
        "exceeding bounded QA samples 3",
        f"{STRESS_AUTHOR} resolution retained candidate count 24 != stored count 25",
    ]


def test_e2e_scale_harness_allows_bounded_resolution_qa_samples() -> None:
    failures = gate_failures(
        audit=_passing_audit(),
        resolution=[
            {
                "entity_type": STRESS_AUTHOR,
                "status": "completed",
                "graph_revision_id": None,
                "activated_revision_id": None,
                "counts": {
                    "candidates_stored": 3,
                    "review_samples_stored": 3,
                },
                "candidate_summary": {"candidate_storage": {"retained": 3}},
            }
        ],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == []


def _passing_audit() -> dict[str, Any]:
    return {"gate_status": "pass", "findings": []}


def _passing_projection() -> dict[str, Any]:
    return {
        "node_count": 1,
        "expected_node_count": 1,
        "edge_count": 2,
        "expected_edge_count": 2,
        "fresh": True,
        "active_entity_graph_revision_id": "same",
        "expected_active_entity_graph_revision_id": "same",
    }
