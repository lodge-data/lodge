from backend.modules.ontology.e2e_scale.audit_summary import (
    findings_by_severity,
    summarize_identity_accuracy_audit,
    summarize_path_audit,
)


def test_findings_by_severity_bounds_warning_findings() -> None:
    audit = {
        "findings": [
            {"severity": "warning", "code": "source_data_identifier_conflicts"},
            {"severity": "error", "code": "network_projection_stale"},
            {"severity": "warning", "code": "missing_entity_unique_identifier_claims"},
        ]
    }

    assert findings_by_severity(audit, severity="warning", limit=1) == [
        {"severity": "warning", "code": "source_data_identifier_conflicts"}
    ]


def test_identity_accuracy_summary_includes_bounded_warning_findings() -> None:
    summary = summarize_identity_accuracy_audit(
        {
            "gate_status": "pass",
            "summary": {"types_without_contract": 0},
            "stage_timings_sec": {"author.entity_type_audit": 0.2},
            "entity_types": [
                {
                    "entity_type": "author",
                    "stage_timings_sec": {"identifier_claim_coverage": 0.1},
                }
            ],
            "findings": [
                {"severity": "warning", "code": "missing_entity_unique_identifier_claims"},
                {"severity": "warning", "code": "source_data_identifier_conflicts"},
            ],
        },
        limit=1,
    )

    assert summary == {
        "gate_status": "pass",
        "summary": {"types_without_contract": 0},
        "error_findings": [],
        "warning_findings": [
            {"severity": "warning", "code": "missing_entity_unique_identifier_claims"}
        ],
        "info_findings": [],
        "stage_timings_sec": {"author.entity_type_audit": 0.2},
        "entity_type_stage_timings_sec": {"author": {"identifier_claim_coverage": 0.1}},
    }


def test_path_audit_summary_preserves_existing_payload_fields() -> None:
    summary = summarize_path_audit(
        {
            "gate_status": "pass",
            "findings": [
                {
                    "severity": "info",
                    "code": "protected_source_data_identifier_conflicts",
                }
            ],
            "relationships": {
                "integrity": {"missing_endpoint_edges": 0},
                "support_distribution": {"supported_edges": 10},
                "stage_timings_sec": {"totals": 0.1},
            },
            "entity_projection": {
                "stage_timings_sec": {"tabular_entity_lineage": 0.15},
            },
            "resolution": {"stage_timings_sec": {"latest_runs_by_type": 0.2}},
            "network_projection": {"stage_timings_sec": {"signature": 0.3}},
            "semantic_relationship_projection": {"semantic_fact_lift_summary": {}},
            "stage_timings_sec": {"relationships": 0.4},
        },
        limit=5,
    )

    assert summary["warning_findings"] == []
    assert summary["info_findings"] == [
        {"severity": "info", "code": "protected_source_data_identifier_conflicts"}
    ]
    assert summary["relationship_integrity"] == {"missing_endpoint_edges": 0}
    assert summary["relationship_support_distribution"] == {"supported_edges": 10}
    assert summary["entity_projection_stage_timings_sec"] == {"tabular_entity_lineage": 0.15}
    assert summary["relationship_stage_timings_sec"] == {"totals": 0.1}
    assert summary["resolution_stage_timings_sec"] == {"latest_runs_by_type": 0.2}
    assert summary["network_projection_stage_timings_sec"] == {"signature": 0.3}
    assert summary["stage_timings_sec"] == {"relationships": 0.4}
