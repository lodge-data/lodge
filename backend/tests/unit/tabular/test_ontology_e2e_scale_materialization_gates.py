from typing import Any

from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_mapping_materialization_failed_rows() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [
                {
                    "severity": "warning",
                    "code": "mapping_materialization_failed_rows",
                    "failed_rows": 42,
                }
            ],
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
    )

    assert failures == [
        "ontology mapping materialization has 42 failed source row(s)"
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
