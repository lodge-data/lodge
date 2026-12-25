from typing import Any

from backend.modules.ontology.e2e_scale.gates import (
    OntologyE2EScaleGateConfig,
    gate_failures,
)
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_source_defined_lift_opportunities() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [
                {
                    "severity": "warning",
                    "code": "semantic_fact_lift_opportunities",
                }
            ],
            "semantic_relationship_projection": {
                "semantic_fact_lift_summary": {
                    "source_defined_lift_opportunity_rows": 250_000,
                    "source_defined_lift_opportunity_fact_types": 3,
                }
            },
        },
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation=_passing_projection(),
        config=OntologyE2EScaleGateConfig(),
    )

    assert failures == [
        (
            "source-defined semantic fact lift opportunities remain for "
            "250000 materialized row(s) across 3 fact type(s)"
        )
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
