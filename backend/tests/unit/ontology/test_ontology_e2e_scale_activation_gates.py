from backend.modules.ontology.e2e_scale.gates import gate_failures
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_unconfigured_graph_changing_resolution_gate() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[
            {
                "entity_type": STRESS_AUTHOR,
                "status": "completed",
                "graph_revision_id": None,
                "activated_revision_id": None,
                "counts": {
                    "graph_changing_decisions": 10,
                    "activation_gate_status": "not_configured",
                },
            }
        ],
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
    )

    assert failures == [
        (
            f"{STRESS_AUTHOR} graph-changing resolution run has activation gate status "
            "'not_configured', expected 'pass'"
        )
    ]
