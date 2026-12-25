from backend.modules.ontology.e2e_scale.storage import (
    storage_health_finding_tables,
    storage_health_findings,
)
from backend.modules.ontology.e2e_scale.storage.maintenance_plan import (
    storage_maintenance_plan,
)


def test_storage_health_findings_flag_large_physical_footprint_per_row() -> None:
    findings = storage_health_findings(
        {
            "tables": {
                "ontology_property_provenance": {
                    "bytes_per_row": 14_511.975,
                    "row_count": 274_704,
                    "mib": 3_801.82,
                },
                "ontology_relationship_contributions": {
                    "bytes_per_row": 16_382.655,
                    "row_count": 79_158,
                    "mib": 1_236.742,
                }
            }
        }
    )

    assert findings == [
        {
            "severity": "warning",
            "code": "storage_physical_footprint_per_row_high",
            "table": "ontology_property_provenance",
            "metric": "bytes_per_row",
            "value": 14_511.975,
            "threshold": 8_192.0,
            "row_count": 274_704,
            "mib": 3_801.82,
            "summary": (
                "ontology_property_provenance has bytes_per_row 14511.975000, above "
                "the scale-health threshold 8192.000000 bytes/row"
            ),
            "recommendation": (
                "Run table rewrite/repack maintenance after large committed prunes; "
                "ordinary VACUUM refreshes statistics but does not return heap files "
                "to a compact physical layout."
            ),
        },
        {
            "severity": "warning",
            "code": "storage_physical_footprint_per_row_high",
            "table": "ontology_relationship_contributions",
            "metric": "bytes_per_row",
            "value": 16_382.655,
            "threshold": 8_192.0,
            "row_count": 79_158,
            "mib": 1_236.742,
            "summary": (
                "ontology_relationship_contributions has bytes_per_row 16382.655000, above "
                "the scale-health threshold 8192.000000 bytes/row"
            ),
            "recommendation": (
                "Run table rewrite/repack maintenance after large committed prunes; "
                "ordinary VACUUM refreshes statistics but does not return heap files "
                "to a compact physical layout."
            ),
        },
    ]


def test_storage_health_findings_ignore_small_tables_and_healthy_large_tables() -> None:
    findings = storage_health_findings(
        {
            "tables": {
                "ontology_property_provenance": {
                    "bytes_per_row": 100_000.0,
                    "row_count": 999,
                    "mib": 100.0,
                },
                "entity_tabular_contributions": {
                    "bytes_per_row": 5_346.456,
                    "row_count": 304_284,
                    "mib": 1_551.477,
                },
                "ontology_relationship_contributions": {
                    "bytes_per_row": 7_900.0,
                    "row_count": 79_158,
                    "mib": 596.0,
                },
                "network_graph_projection_edges": {
                    "index_to_heap_ratio": 1.80,
                    "index_bytes_per_row": 300.0,
                    "row_count": 6_000,
                    "mib": 2.5,
                },
                "entity_relationships": {
                    "index_to_heap_ratio": 1.80,
                    "index_bytes_per_row": 300.0,
                    "row_count": 6_000,
                    "mib": 2.5,
                },
                "entities": {
                    "index_to_heap_ratio": 1.80,
                    "index_bytes_per_row": 1_250.0,
                    "row_count": 100_000,
                    "mib": 190.0,
                },
            }
        }
    )

    assert findings == []


def test_storage_health_findings_still_flag_large_projection_index_ratio() -> None:
    findings = storage_health_findings(
        {
            "tables": {
                "network_graph_projection_edges": {
                    "index_to_heap_ratio": 1.80,
                    "index_bytes_per_row": 768.0,
                    "row_count": 450_000,
                    "mib": 188.0,
                },
            }
        }
    )

    assert findings == [
        {
            "severity": "warning",
            "code": "storage_index_to_heap_ratio_high",
            "table": "network_graph_projection_edges",
            "metric": "index_to_heap_ratio",
            "value": 1.8,
            "threshold": 1.55,
            "secondary_metric": "index_bytes_per_row",
            "secondary_value": 768.0,
            "secondary_threshold": 512.0,
            "row_count": 450_000,
            "mib": 188.0,
            "summary": (
                "network_graph_projection_edges has index_to_heap_ratio 1.800000 "
                "and index_bytes_per_row 768.000000, above the scale-health "
                "thresholds 1.550000 index-to-heap ratio and "
                "512.000000 index bytes/row"
            ),
            "recommendation": (
                "Run REINDEX on high-churn ontology tables after repeated projection "
                "or resolution churn; large indexes slow write-heavy scale runs."
            ),
        }
    ]


def test_storage_health_findings_flag_compactable_candidate_table_bloat() -> None:
    findings = storage_health_findings(
        {
            "tables": {
                "entity_resolution_candidates": {
                    "bytes_per_row": 188_244.44,
                    "row_count": 382,
                    "mib": 68.578,
                },
            }
        }
    )

    assert findings == [
        {
            "severity": "warning",
            "code": "storage_physical_footprint_per_row_high",
            "table": "entity_resolution_candidates",
            "metric": "bytes_per_row",
            "value": 188_244.44,
            "threshold": 16_384.0,
            "row_count": 382,
            "mib": 68.578,
            "summary": (
                "entity_resolution_candidates has bytes_per_row 188244.440000, above "
                "the scale-health threshold 16384.000000 bytes/row"
            ),
            "recommendation": (
                "Run table rewrite/repack maintenance after large committed prunes; "
                "ordinary VACUUM refreshes statistics but does not return heap files "
                "to a compact physical layout."
            ),
        }
    ]


def test_storage_health_findings_flag_dead_rows_and_large_indexes() -> None:
    findings = storage_health_findings(
        {
            "tables": {
                "entity_identifier_claims": {
                    "estimated_dead_row_ratio": 0.15856,
                    "index_to_heap_ratio": 1.116218,
                    "index_bytes_per_row": 1_000.0,
                    "row_count": 788_325,
                    "mib": 1_330.461,
                },
                "ontology_entity_contributions": {
                    "estimated_dead_row_ratio": 0.005749,
                    "index_to_heap_ratio": 2.649409,
                    "index_bytes_per_row": 3_100.0,
                    "row_count": 145_265,
                    "mib": 444.25,
                },
            }
        }
    )

    assert findings == [
        {
            "severity": "warning",
            "code": "storage_estimated_dead_row_ratio_high",
            "table": "entity_identifier_claims",
            "metric": "estimated_dead_row_ratio",
            "value": 0.15856,
            "threshold": 0.1,
            "row_count": 788_325,
            "mib": 1_330.461,
            "summary": (
                "entity_identifier_claims has estimated_dead_row_ratio 0.158560, above "
                "the scale-health threshold 0.100000 dead-row ratio"
            ),
            "recommendation": (
                "Run VACUUM (ANALYZE) on high-churn ontology tables before trusting "
                "scale measurements or planning another large projection/resolution run."
            ),
        },
        {
            "severity": "warning",
            "code": "storage_index_to_heap_ratio_high",
            "table": "ontology_entity_contributions",
            "metric": "index_to_heap_ratio",
            "value": 2.649409,
            "threshold": 2.0,
            "secondary_metric": "index_bytes_per_row",
            "secondary_value": 3_100.0,
            "secondary_threshold": 2_048.0,
            "row_count": 145_265,
            "mib": 444.25,
            "summary": (
                "ontology_entity_contributions has index_to_heap_ratio 2.649409 "
                "and index_bytes_per_row 3100.000000, above the scale-health "
                "thresholds 2.000000 index-to-heap ratio and "
                "2048.000000 index bytes/row"
            ),
            "recommendation": (
                "Run REINDEX on high-churn ontology tables after repeated projection "
                "or resolution churn; large indexes slow write-heavy scale runs."
            ),
        },
    ]


def test_storage_health_findings_flag_projection_dead_rows() -> None:
    findings = storage_health_findings(
        {
            "tables": {
                "network_graph_projection_nodes": {
                    "estimated_dead_row_ratio": 0.257168,
                    "index_to_heap_ratio": 1.02464,
                    "index_bytes_per_row": 240.0,
                    "row_count": 475_062,
                    "mib": 175.938,
                },
                "network_graph_projection_edges": {
                    "estimated_dead_row_ratio": 0.067567,
                    "index_to_heap_ratio": 1.328289,
                    "index_bytes_per_row": 300.0,
                    "row_count": 1_244_025,
                    "mib": 595.125,
                },
            }
        }
    )

    assert findings == [
        {
            "severity": "warning",
            "code": "storage_estimated_dead_row_ratio_high",
            "table": "network_graph_projection_nodes",
            "metric": "estimated_dead_row_ratio",
            "value": 0.257168,
            "threshold": 0.1,
            "row_count": 475_062,
            "mib": 175.938,
            "summary": (
                "network_graph_projection_nodes has estimated_dead_row_ratio 0.257168, "
                "above the scale-health threshold 0.100000 dead-row ratio"
            ),
            "recommendation": (
                "Run VACUUM (ANALYZE) on high-churn ontology tables before trusting "
                "scale measurements or planning another large projection/resolution run."
            ),
        }
    ]


def test_storage_health_findings_flag_stale_resolution_candidates() -> None:
    findings = storage_health_findings(
        {
            "tables": {},
            "candidate_retention": {
                "stale_non_review_rows": 18_882,
                "inactive_contract_non_review_rows": 18_882,
                "active_policy_unretained_non_review_rows": 0,
            },
        }
    )

    assert findings == [
        {
            "severity": "warning",
            "code": "resolution_stale_non_review_candidates_retained",
            "table": "entity_resolution_candidates",
            "metric": "stale_non_review_rows",
            "value": 18_882,
            "threshold": 0,
            "row_count": 18_882,
            "inactive_contract_non_review_rows": 18_882,
            "active_policy_unretained_non_review_rows": 0,
            "summary": (
                "entity_resolution_candidates retains 18882 stale non-review pair "
                "rows that aggregate-first resolution policy does not retain"
            ),
            "recommendation": (
                "Run stale candidate pruning before trusting candidate storage "
                "growth on large resolution runs."
            ),
        }
    ]


def test_storage_health_finding_tables_returns_allowlisted_findings_in_storage_order() -> None:
    tables = storage_health_finding_tables(
        {
            "tables": {
                "ontology_property_provenance": {
                    "bytes_per_row": 14_511.975,
                    "row_count": 274_704,
                    "mib": 3_801.82,
                },
                "ontology_relationship_contributions": {
                    "bytes_per_row": 16_382.655,
                    "row_count": 79_158,
                    "mib": 1_236.742,
                },
                "entities": {
                    "bytes_per_row": 10_000.0,
                    "row_count": 100_000,
                    "mib": 953.674,
                },
                "not_a_maintenance_table": {
                    "bytes_per_row": 100_000.0,
                    "row_count": 100_000,
                    "mib": 9_536.743,
                },
            }
        }
    )

    assert tables == (
        "entities",
        "ontology_property_provenance",
        "ontology_relationship_contributions",
    )


def test_storage_health_finding_tables_only_selects_physical_rewrite_findings() -> None:
    tables = storage_health_finding_tables(
        {
            "health_findings": [
                {
                    "code": "storage_estimated_dead_row_ratio_high",
                    "table": "entity_identifier_claims",
                },
                {
                    "code": "storage_index_to_heap_ratio_high",
                    "table": "ontology_entity_contributions",
                },
                {
                    "code": "storage_physical_footprint_per_row_high",
                    "table": "ontology_relationship_contributions",
                },
            ]
        }
    )

    assert tables == ("ontology_relationship_contributions",)


def test_storage_maintenance_plan_groups_health_findings_by_safe_action() -> None:
    findings = [
        {
            "code": "storage_estimated_dead_row_ratio_high",
            "table": "entity_identifier_claims",
        },
        {
            "code": "storage_index_to_heap_ratio_high",
            "table": "ontology_entity_contributions",
        },
        {
            "code": "storage_physical_footprint_per_row_high",
            "table": "ontology_relationship_contributions",
        },
        {
            "code": "storage_index_to_heap_ratio_high",
            "table": "not_a_maintenance_table",
        },
        {
            "code": "resolution_stale_non_review_candidates_retained",
            "table": "entity_resolution_candidates",
        },
    ]
    plan = storage_maintenance_plan(
        health_findings=findings,
    )

    assert plan == {
        "vacuum_analyze_tables": ["entity_identifier_claims"],
        "reindex_tables": ["ontology_entity_contributions"],
        "rewrite_tables": ["ontology_relationship_contributions"],
        "prune_stale_resolution_candidates": True,
        "commands": [
            {
                "action": "prune_stale_resolution_candidates",
                "tables": ["entity_resolution_candidates"],
                "command": (
                    "python -m backend.scripts.ontology.ontology_storage_maintenance "
                    "--apply --prune-stale-resolution-candidates"
                ),
            },
            {
                "action": "vacuum_analyze",
                "tables": ["entity_identifier_claims"],
                "command": (
                    "python -m backend.scripts.ontology.ontology_storage_maintenance "
                    "--apply --table entity_identifier_claims"
                ),
            },
            {
                "action": "reindex",
                "tables": ["ontology_entity_contributions"],
                "command": (
                    "python -m backend.scripts.ontology.ontology_storage_maintenance "
                    "--apply --reindex --table ontology_entity_contributions"
                ),
            },
            {
                "action": "rewrite",
                "tables": ["ontology_relationship_contributions"],
                "command": (
                    "python -m backend.scripts.ontology.ontology_storage_maintenance "
                    "--apply --rewrite --table ontology_relationship_contributions"
                ),
            },
        ],
    }
