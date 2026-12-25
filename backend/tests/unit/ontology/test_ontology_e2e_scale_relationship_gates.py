from typing import Any

from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_relationship_counter_failures() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "relationships": {
                "integrity": {
                    "missing_endpoint_edges": 1,
                    "cross_scope_endpoint_edges": 2,
                    "archived_endpoint_edges": 3,
                    "undefined_relationship_type_edges": 4,
                    "endpoint_type_mismatch_edges": 5,
                    "canonical_self_loop_edges": 6,
                },
                "contribution_integrity": {
                    "unbound_contributions": 7,
                    "missing_relationship_contributions": 8,
                    "relationship_read_model_mismatch_contributions": 9,
                },
                "support_distribution": {
                    "unsupported_edges": 10,
                    "supported_edges_missing_evidence_locator": 11,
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
        "relationship projection has 1 missing endpoint relationship edge(s)",
        "relationship projection has 2 cross-scope endpoint relationship edge(s)",
        "relationship projection has 3 archived endpoint relationship edge(s)",
        "relationship projection has 4 undefined relationship type edge(s)",
        "relationship projection has 5 endpoint type mismatch edge(s)",
        "relationship projection has 6 canonical self-loop relationship edge(s)",
        "relationship projection has 7 unbound contribution(s)",
        (
            "relationship projection has 8 contribution(s) pointing at "
            "missing relationships"
        ),
        (
            "relationship projection has 9 contribution(s) mismatched with "
            "canonical relationships"
        ),
        "relationship projection has 10 unsupported canonical edge(s)",
        "relationship projection has 11 supported edge(s) without evidence locator(s)",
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
