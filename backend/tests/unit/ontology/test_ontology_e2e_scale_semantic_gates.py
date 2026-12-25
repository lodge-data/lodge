"""Semantic gate behavior for ontology E2E scale validation."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_gate_allows_reinforced_semantic_edge_support() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
        semantic_scope_validation={
            "enabled": True,
            "expected_fact_rows": 3,
            "tabular_relationship_join_contributions": 6,
            "semantic_fact_lift_contributions": 3,
            "semantic_fact_lift_edges": 1,
            "semantic_fact_lift_unbound_contributions": 0,
            "semantic_fact_lift_duplicate_support_contributions": 2,
            "semantic_fact_lift_evidence_located": 3,
            "semantic_fact_lift_endpoint_validated_contributions": 3,
            "semantic_fact_lift_endpoint_mismatch_contributions": 0,
        },
    )

    assert failures == []


def test_e2e_scale_gate_reports_current_semantic_scope_endpoint_failures() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
        semantic_scope_validation={
            "enabled": True,
            "expected_fact_rows": 3,
            "tabular_relationship_join_contributions": 5,
            "semantic_fact_lift_contributions": 2,
            "semantic_fact_lift_edges": 1,
            "semantic_fact_lift_unbound_contributions": 1,
            "semantic_fact_lift_duplicate_support_contributions": 1,
            "semantic_fact_lift_evidence_located": 2,
            "semantic_fact_lift_endpoint_validated_contributions": 2,
            "semantic_fact_lift_endpoint_mismatch_contributions": 1,
        },
    )

    assert failures == [
        "current semantic fact-lift tabular relationship contribution count 5 != expected 6",
        "current semantic fact-lift contribution count 2 != expected 3",
        "current semantic fact-lift supported edge contribution count 2 != expected 3",
        "current semantic fact-lift has 1 unbound contribution(s)",
        "current semantic fact-lift evidence coverage 2 != expected 3",
        "current semantic fact-lift endpoint validation coverage 2 != expected 3",
        "current semantic fact-lift has 1 endpoint mismatch contribution(s)",
    ]


def test_e2e_scale_gate_fails_configured_semantic_lifts_without_outputs() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
        semantic_scope_validation={
            "enabled": False,
            "semantic_fact_lift_output_coverage": {
                "configured_lifts_without_outputs": 2,
                "missing_output_latest_materialized_rows": 500,
            },
        },
    )

    assert failures == [
        "source-defined semantic fact lifts have "
        "2 configured lift(s) with materialized source rows and no outputs "
        "across 500 latest materialized row(s)"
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
