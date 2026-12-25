from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_identity_accuracy_failures() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation={
            "node_count": 1,
            "expected_node_count": 1,
            "edge_count": 2,
            "expected_edge_count": 2,
            "fresh": True,
            "active_entity_graph_revision_id": "same",
            "expected_active_entity_graph_revision_id": "same",
        },
        identity_accuracy_audit={
            "gate_status": "fail",
            "findings": [
                {
                    "severity": "error",
                    "message": "trial has missing source-defined identity contract",
                },
                {
                    "severity": "warning",
                    "message": "informational QA sample",
                },
            ],
        },
    )

    assert failures == [
        "identity resolution accuracy gate failed",
        (
            "identity resolution accuracy error: "
            "trial has missing source-defined identity contract"
        ),
    ]
