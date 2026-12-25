from backend.modules.ontology.e2e_scale.gates import (
    OntologyE2EScaleGateConfig,
    gate_failures,
)


def test_e2e_scale_harness_reports_storage_health_failures() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={"stress_author": 1},
        expected_counts={"stress_author": 1},
        projection_validation={
            "node_count": 1,
            "expected_node_count": 1,
            "edge_count": 2,
            "expected_edge_count": 2,
            "fresh": True,
            "active_entity_graph_revision_id": "same",
            "expected_active_entity_graph_revision_id": "same",
        },
        storage={
            "health_findings": [
                {
                    "severity": "warning",
                    "table": "entity_resolution_candidates",
                    "summary": (
                        "entity_resolution_candidates has bytes_per_row 188244.440000, "
                        "above the scale-health threshold 16384.000000 bytes/row"
                    ),
                }
            ],
        },
        config=OntologyE2EScaleGateConfig(),
    )

    assert failures == [
        (
            "entity_resolution_candidates storage health finding: "
            "entity_resolution_candidates has bytes_per_row 188244.440000, "
            "above the scale-health threshold 16384.000000 bytes/row"
        )
    ]


def test_e2e_scale_harness_can_treat_storage_health_as_diagnostic() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={"stress_author": 1},
        expected_counts={"stress_author": 1},
        projection_validation={
            "node_count": 1,
            "expected_node_count": 1,
            "edge_count": 2,
            "expected_edge_count": 2,
            "fresh": True,
            "active_entity_graph_revision_id": "same",
            "expected_active_entity_graph_revision_id": "same",
        },
        storage={
            "health_findings": [
                {
                    "severity": "warning",
                    "table": "network_graph_projection_edges",
                    "summary": "network_graph_projection_edges has index bloat",
                }
            ],
        },
        config=OntologyE2EScaleGateConfig(enforce_storage_health=False),
    )

    assert failures == []
