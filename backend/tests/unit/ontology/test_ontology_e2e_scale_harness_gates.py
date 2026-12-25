from backend.modules.ontology.e2e_scale.gates import (
    OntologyE2EScaleGateConfig,
    gate_failures,
)
from backend.modules.ontology.stress_fixture import STRESS_AUTHOR


def test_e2e_scale_harness_reports_projection_count_mismatches() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        projection_validation={
            "node_count": 1,
            "expected_node_count": 2,
            "edge_count": 3,
            "expected_edge_count": 4,
            "fresh": False,
            "active_entity_graph_revision_id": "old",
            "expected_active_entity_graph_revision_id": "new",
        },
    )

    assert failures == [
        "network projection node count does not match active eligible entities",
        "network projection edge count does not match canonical relationships",
        "network projection signature is stale",
        "network projection is not tied to the active graph revision",
    ]


def test_e2e_scale_harness_skips_absolute_count_gate_for_existing_stress_types() -> None:
    failures = gate_failures(
        audit={"gate_status": "pass", "findings": []},
        resolution=[],
        baseline_counts={STRESS_AUTHOR: 100},
        active_counts={STRESS_AUTHOR: 100},
        expected_counts={STRESS_AUTHOR: 3},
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

    assert failures == []


def test_e2e_scale_harness_reports_storage_budget_failures() -> None:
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
        storage={
            "database_mib": 12.5,
            "tables": {
                "ontology_relationship_contributions": {
                    "mib": 9.0,
                    "bytes_per_row": 1200.0,
                    "index_to_heap_ratio": 2.5,
                    "estimated_dead_row_ratio": 0.3,
                }
            },
        },
        config=OntologyE2EScaleGateConfig(
            max_database_mib=10.0,
            max_table_mib={"ontology_relationship_contributions": 8.0},
            max_table_bytes_per_row={"ontology_relationship_contributions": 1000.0},
            max_table_index_to_heap_ratio={"ontology_relationship_contributions": 2.0},
            max_table_estimated_dead_row_ratio={"ontology_relationship_contributions": 0.1},
        ),
    )

    assert failures == [
        "database footprint 12.500 MiB exceeds budget 10.000 MiB",
        "ontology_relationship_contributions footprint 9.000 MiB exceeds budget 8.000 MiB",
        (
            "ontology_relationship_contributions footprint 1200.000 bytes/row exceeds "
            "budget 1000.000 bytes/row"
        ),
        "ontology_relationship_contributions index-to-heap ratio 2.500000 exceeds budget 2.000000",
        (
            "ontology_relationship_contributions estimated dead-row ratio 0.300000 "
            "exceeds budget 0.100000"
        ),
    ]


def test_e2e_scale_harness_reports_runtime_budget_failures() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "stage_timings_sec": {"relationships": 3.2},
        },
        resolution=[
            {
                "entity_type": STRESS_AUTHOR,
                "status": "completed",
                "graph_revision_id": None,
                "activated_revision_id": None,
                "stage_timings_sec": {
                    "candidate_build": 4.5,
                    "graph_revision_compile.membership_apply": 6.5,
                    "total": 8.0,
                },
            }
        ],
        baseline_counts={},
        active_counts={STRESS_AUTHOR: 1},
        expected_counts={STRESS_AUTHOR: 1},
        fixture={
            "sql_stage_timings_sec": {
                "insert_relationships": 12.4,
            },
            "semantic_fact_lift": {
                "materialization_runs": {
                    "authors": {
                        "stage_timings_sec": {"stale_cleanup": 0.2},
                    },
                    "facts": {
                        "stage_timings_sec": {
                            "relationship_target_resolvers": 5.9,
                            "stale_cleanup": 11.2,
                        },
                        "semantic_fact_lift_summary": {
                            "stage_timings_sec": {"delete_stale_outputs": 1.7},
                        },
                    },
                },
            },
        },
        projection_validation={
            "node_count": 1,
            "expected_node_count": 1,
            "edge_count": 2,
            "expected_edge_count": 2,
            "fresh": True,
            "active_entity_graph_revision_id": "same",
            "expected_active_entity_graph_revision_id": "same",
            "projection_stage_timings_sec": {"insert_edges": 7.5},
        },
        stage_timings={"fixture": 10.5},
        config=OntologyE2EScaleGateConfig(
            max_stage_seconds={"fixture": 10.0},
            max_fixture_sql_stage_seconds={"insert_relationships": 12.0},
            max_audit_stage_seconds={"relationships": 2.0},
            max_resolution_stage_seconds={
                f"{STRESS_AUTHOR}.candidate_build": 4.0,
                "*.graph_revision_compile.membership_apply": 6.0,
            },
            max_projection_stage_seconds={"insert_edges": 7.0},
            max_semantic_materialization_stage_seconds={
                "*.stale_cleanup": 0.1,
                "facts.relationship_target_resolvers": 5.0,
                "facts.semantic_fact_lift.delete_stale_outputs": 1.0,
            },
        ),
    )

    assert failures == [
        "stage fixture took 10.500s, exceeding budget 10.000s",
        "fixture SQL stage insert_relationships took 12.400s, exceeding budget 12.000s",
        "audit stage relationships took 3.200s, exceeding budget 2.000s",
        "projection stage insert_edges took 7.500s, exceeding budget 7.000s",
        f"resolution stage {STRESS_AUTHOR}.candidate_build took 4.500s, exceeding budget 4.000s",
        (
            f"resolution stage {STRESS_AUTHOR}.graph_revision_compile.membership_apply "
            "took 6.500s, exceeding budget 6.000s"
        ),
        "semantic materialization stage authors.stale_cleanup took 0.200s, exceeding budget 0.100s",
        (
            "semantic materialization stage facts.relationship_target_resolvers took "
            "5.900s, exceeding budget 5.000s"
        ),
        "semantic materialization stage facts.stale_cleanup took 11.200s, exceeding budget 0.100s",
        (
            "semantic materialization stage facts.semantic_fact_lift.delete_stale_outputs "
            "took 1.700s, exceeding budget 1.000s"
        ),
    ]


def test_e2e_scale_harness_reports_semantic_quality_failures() -> None:
    failures = gate_failures(
        audit={
            "gate_status": "pass",
            "findings": [],
            "semantic_relationship_projection": {
                "semantic_fact_lift_summary": {
                    "edge_materialization_ratio": 0.98,
                    "evidence_coverage_ratio": 0.75,
                }
            },
        },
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
        config=OntologyE2EScaleGateConfig(
            min_semantic_edge_materialization_ratio=0.99,
            min_semantic_evidence_coverage_ratio=0.9,
        ),
    )

    assert failures == [
        "semantic fact lift edge materialization ratio 0.980000 is below required 0.990000",
        "semantic fact lift evidence coverage ratio 0.750000 is below required 0.900000",
    ]


def test_e2e_scale_harness_reports_semantic_integrity_failures() -> None:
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
        semantic_scope_validation={
            "enabled": True,
            "expected_fact_rows": 3,
            "tabular_relationship_join_contributions": 6,
            "semantic_fact_lift_contributions": 3,
            "semantic_fact_lift_edges": 3,
            "semantic_fact_lift_unbound_contributions": 0,
            "semantic_fact_lift_missing_relationships": 4,
            "semantic_fact_lift_duplicate_support_contributions": 0,
            "semantic_fact_lift_evidence_located": 3,
            "semantic_fact_lift_missing_source_locators": 5,
            "semantic_fact_lift_missing_evidence_locators": 6,
            "semantic_fact_lift_read_model_endpoint_mismatches": 7,
            "semantic_fact_lift_read_model_source_mismatches": 8,
            "semantic_fact_lift_endpoint_validated_contributions": 3,
            "semantic_fact_lift_endpoint_mismatch_contributions": 0,
        },
    )

    assert failures == [
        "current semantic fact-lift has 4 contribution pointing at missing edge(s)",
        "current semantic fact-lift has 5 contribution missing source locator(s)",
        "current semantic fact-lift has 6 contribution missing evidence locator(s)",
        "current semantic fact-lift has 7 read-model endpoint mismatch(s)",
        "current semantic fact-lift has 8 read-model source mismatch(s)",
    ]


def test_e2e_scale_harness_reports_current_fixture_scope_failures() -> None:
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
        fixture_scope_validation={
            "enabled": True,
            "actual": {"entities": 9, "relationships": 20},
            "expected": {"entities": 10, "relationships": 21},
        },
    )

    assert failures == [
        "current fixture source projection entities count 9 != expected 10",
        "current fixture source projection relationships count 20 != expected 21",
    ]
