from typing import Any

from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_network_projection_audit_staleness() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "network_projection": {
                "status": "stale",
                "edge_count": 10,
                "projection_relationship_count": 10,
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "network projection audit status is 'stale', expected 'fresh'"
    ]


def test_e2e_scale_harness_reports_network_projection_relationship_drift() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "network_projection": {
                "status": "fresh",
                "edge_count": 10,
                "projection_relationship_count": 12,
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "network projection edge count 10 != eligible relationship count 12"
    ]


def test_e2e_scale_harness_reports_fresh_projection_missing_eligible_nodes() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "network_projection": {
                "status": "fresh",
                "edge_count": 10,
                "projection_relationship_count": 10,
                "node_coverage": {
                    "totals": {
                        "missing_eligible_nodes": 3,
                        "projected_excluded_nodes": 0,
                    }
                },
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "network projection is missing 3 eligible active node(s)"
    ]


def test_e2e_scale_harness_reports_projection_excluded_node_leak() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "network_projection": {
                "status": "fresh",
                "edge_count": 10,
                "projection_relationship_count": 10,
                "node_coverage": {
                    "totals": {
                        "missing_eligible_nodes": 0,
                        "projected_excluded_nodes": 2,
                    }
                },
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "network projection contains 2 policy-excluded node(s)"
    ]


def test_e2e_scale_harness_reports_projection_edge_integrity_failures() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "network_projection": {
                "status": "fresh",
                "edge_count": 10,
                "projection_relationship_count": 10,
                "node_coverage": {
                    "totals": {
                        "missing_eligible_nodes": 0,
                        "projected_excluded_nodes": 0,
                    }
                },
                "edge_integrity": {
                    "archived_endpoint_edges": 3,
                    "policy_excluded_endpoint_edges": 2,
                    "self_loop_edges": 1,
                },
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "network projection contains 3 edge endpoint archived after revision mapping(s)",
        "network projection contains 2 policy-excluded edge endpoint(s)",
        "network projection contains 1 self-loop edge after revision mapping(s)",
    ]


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
