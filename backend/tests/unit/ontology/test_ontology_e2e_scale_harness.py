import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.db.session import set_control_session_factory
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.harness import (
    OntologyE2EScaleHarnessConfig,
    run_ontology_e2e_scale_harness,
)
from backend.modules.ontology.stress_fixture import (
    DERIVED_MENTION,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_DOCUMENT_INSTITUTION,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
    OntologyStressFixtureConfig,
)
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests", "acting_admin")


def test_e2e_scale_harness_runs_committed_projection_resolution_network_path(
    db_session: Session,
    project: Project,
    engine: Engine,
) -> None:
    set_control_session_factory(lambda: Session(engine))
    payload = run_ontology_e2e_scale_harness(
        db_session,
        config=OntologyE2EScaleHarnessConfig(
            stress_fixture=OntologyStressFixtureConfig(
                project_id=project.id,
                batch_tag="unit-e2e-scale-harness",
                author_groups=4,
                author_duplicates=2,
                publication_groups=3,
                publication_duplicates=2,
                institution_groups=2,
                institution_duplicates=2,
                relationships=6,
                derived_mentions=3,
                same_name_author_groups=4,
                publication_conflict_groups=0,
                semantic_fact_lift_rows=3,
                document_hard_id_groups=2,
                document_ambiguous_groups=2,
                document_duplicates=2,
                document_mentions_per_doc=2,
                document_relationships=3,
            ),
            sample_size=3,
            audit_limit=10,
            commit_before_audit=True,
        ),
    )

    assert payload["gate_status"] == "pass", payload["gate_failures"]
    assert payload["gate_failures"] == []
    assert payload["baseline_active_counts"] == {}
    assert payload["active_counts"][STRESS_AUTHOR] == 4
    assert payload["active_counts"][STRESS_PUBLICATION] == 3
    assert payload["active_counts"][STRESS_INSTITUTION] == 2
    assert payload["active_counts"][STRESS_DOCUMENT_INSTITUTION] == 6
    assert payload["active_counts"][DERIVED_MENTION] == 3
    assert payload["active_counts"][STRESS_AUTHORSHIP_FACT] == 3
    assert payload["expected_active_counts"] == {
        STRESS_AUTHOR: 4,
        STRESS_PUBLICATION: 3,
        STRESS_INSTITUTION: 2,
        STRESS_DOCUMENT_INSTITUTION: 6,
        DERIVED_MENTION: 3,
        STRESS_AUTHORSHIP_FACT: 3,
    }
    assert payload["projection"]["node_count"] == payload["projection"]["expected_node_count"]
    assert payload["projection"]["edge_count"] == payload["projection"]["expected_edge_count"]
    assert payload["projection"]["fresh"] is True
    assert (
        payload["projection"]["active_entity_graph_revision_id"]
        == payload["projection"]["expected_active_entity_graph_revision_id"]
    )
    assert payload["fixture_scope_validation"] == {
        "enabled": True,
        "batch_tag": "unit-e2e-scale-harness",
        "source_asset_kind": "ontology_stress_fixture",
        "source_asset_id": payload["fixture"]["source_asset_id"],
        "actual": {
            "entities": 21,
            "entity_contributions": 21,
            "identifier_claims": 24,
            "relationships": 21,
            "relationship_contributions": 21,
        },
        "expected": {
            "entities": 21,
            "entity_contributions": 21,
            "identifier_claims": 24,
            "relationships": 21,
            "relationship_contributions": 21,
        },
    }
    assert payload["fixture"]["unstructured_documents"] == {
        "enabled": True,
        "entity_type": STRESS_DOCUMENT_INSTITUTION,
        "hard_id_groups": 2,
        "ambiguous_groups": 2,
        "documents_per_group": 2,
        "mentions_per_document": 2,
        "documents": 8,
        "chunks": 8,
        "canonical_entities": 6,
        "entity_contributions": 16,
        "entity_document_contributions": 14,
        "identifier_claims": 8,
        "relationships": 3,
        "relationship_contributions": 3,
        "entity_asset_executions": 11,
        "stage_timings_sec": payload["fixture"]["unstructured_documents"]["stage_timings_sec"],
    }
    assert payload["semantic_scope_validation"] == {
        "enabled": True,
        "fact_mapping_id": payload["fixture"]["semantic_fact_lift"]["mapping_ids"]["facts"],
        "expected_fact_rows": 3,
        "expected_tabular_relationship_join_contributions": 6,
        "expected_semantic_fact_lift_contributions": 3,
        "tabular_relationship_join_contributions": 6,
        "semantic_fact_lift_contributions": 3,
        "semantic_fact_lift_edges": 3,
        "semantic_fact_lift_unbound_contributions": 0,
        "semantic_fact_lift_missing_relationships": 0,
        "semantic_fact_lift_duplicate_support_contributions": 0,
        "semantic_fact_lift_evidence_located": 3,
        "semantic_fact_lift_missing_source_locators": 0,
        "semantic_fact_lift_missing_evidence_locators": 0,
        "semantic_fact_lift_read_model_endpoint_mismatches": 0,
        "semantic_fact_lift_read_model_source_mismatches": 0,
        "semantic_fact_lift_endpoint_validated_contributions": 3,
        "semantic_fact_lift_endpoint_mismatch_contributions": 0,
        "edge_materialization_ratio": 1.0,
        "distinct_edge_materialization_ratio": 1.0,
        "evidence_coverage_ratio": 1.0,
        "semantic_fact_lift_output_coverage": {
            "configured_lifts": 1,
            "configured_lifts_with_materialized_rows": 1,
            "latest_materialized_rows": 3,
            "semantic_lift_contributions": 3,
            "semantic_lift_edges": 3,
            "configured_lifts_without_outputs": 0,
            "missing_output_latest_materialized_rows": 0,
            "by_lift": [
                {
                    "mapping_id": payload["fixture"]["semantic_fact_lift"]["mapping_ids"]["facts"],
                    "mapping_name": "Stress semantic authorship fact mapping",
                    "fact_entity_type": STRESS_AUTHORSHIP_FACT,
                    "semantic_lift_key": "stress_authored_publication",
                    "relationship_types": ["stress_semantic_authored"],
                    "latest_materialized_rows": 3,
                    "semantic_lift_contributions": 3,
                    "semantic_lift_edges": 3,
                }
            ],
        },
        "semantic_fact_lift_output_failure_samples": [],
    }
    assert payload["unstructured_scope_validation"] == {
        "enabled": True,
        "document_entity_contributions": 16,
        "source_documents": 8,
        "canonical_entities": 6,
        "document_entity_unprojected_contributions": 0,
        "document_entity_missing_entities": 0,
        "document_entity_missing_source_locators": 0,
        "document_entity_missing_evidence_locators": 0,
        "document_entity_missing_source_documents": 0,
        "document_entity_missing_evidence_chunks": 0,
        "document_entity_document_contribution_mismatches": 0,
        "document_entity_attribution_source_mismatches": 0,
        "document_entity_read_model_source_mismatches": 0,
        "document_hard_identifier_claim_coverage": {
            "expected_hard_identifier_claims": 8,
            "linked_hard_identifier_claims": 8,
            "entity_level_hard_identifier_claims": 0,
            "missing_linked_hard_identifier_claims": 0,
        },
        "document_source_context_identifier_coverage": {
            "specs": 0,
            "document_entities_with_source_context": 0,
            "source_fact_rows": 0,
            "unique_context_matches": 0,
            "unique_context_matches_with_claims": 0,
            "missing_source_context_identifier_claims": 0,
            "ambiguous_context_matches": 0,
            "source_name_mismatch_entities": 0,
            "by_spec": [],
        },
        "document_source_context_identifier_failure_samples": [],
        "document_entity_execution_queue": {
            "eligible_documents": 11,
            "executions": 11,
            "documents_without_execution": 0,
            "documents_with_multiple_executions": 0,
            "invalid_dedupe_key_executions": 0,
            "queued": 0,
            "running": 0,
            "succeeded": 11,
            "dead_letter": 0,
            "cancelled": 0,
            "non_succeeded_executions": 0,
            "stale_succeeded_executions": 0,
            "oldest_queued_at": None,
            "oldest_running_started_at": None,
            "oldest_dead_lettered_at": None,
            "oldest_cancelled_at": None,
        },
        "document_relationships": 3,
        "document_relationship_contributions": 3,
        "document_relationship_unbound_contributions": 0,
        "document_relationship_missing_relationships": 0,
        "document_relationship_missing_source_locators": 0,
        "document_relationship_missing_evidence_locators": 0,
        "document_relationship_missing_or_archived_endpoints": 0,
        "document_relationship_read_model_endpoint_mismatches": 0,
        "document_relationship_read_model_source_mismatches": 0,
        "document_relationship_missing_source_documents": 0,
        "document_relationship_missing_evidence_chunks": 0,
        "document_relationship_endpoint_source_document_mismatches": 0,
        "document_relationship_self_loops": 0,
        "cross_document_same_name_merges_without_hard_ids": 0,
        "cross_document_same_name_merge_samples": [],
        "same_document_non_person_duplicate_blocks": 0,
        "same_document_non_person_duplicate_samples": [],
    }
    assert payload["resolution_fidelity_validation"] == {
        "enabled": True,
        "batch_tag": "unit-e2e-scale-harness",
        "source_asset_kind": "ontology_stress_fixture",
        "source_asset_id": payload["fixture"]["source_asset_id"],
        "hard_identifier_contracts": 3,
        "hard_identifier_claims": 24,
        "hard_identifier_groups": 12,
        "split_hard_identifier_groups": 0,
        "split_hard_identifier_group_samples": [],
        "canonical_hard_identifier_conflicts": 0,
        "canonical_hard_identifier_conflict_samples": [],
        "probabilistic_entity_type": STRESS_PROBABILISTIC_ORGANIZATION,
        "probabilistic_entity_count": 0,
        "probabilistic_source_groups": 0,
        "probabilistic_auto_groups": 0,
        "probabilistic_review_groups": 0,
        "split_probabilistic_auto_groups": 0,
        "split_probabilistic_auto_group_samples": [],
        "overmerged_probabilistic_review_groups": 0,
        "overmerged_probabilistic_review_group_samples": [],
        "cross_group_probabilistic_canonical_clusters": 0,
        "cross_group_probabilistic_canonical_cluster_samples": [],
        "probabilistic_pseudonym_groups": 0,
        "merged_probabilistic_pseudonym_groups": 0,
        "merged_probabilistic_pseudonym_group_samples": [],
        "pseudonym_author_entity_type": STRESS_AUTHOR,
        "pseudonym_author_groups": 0,
        "unmerged_pseudonym_author_groups": 0,
        "unmerged_pseudonym_author_group_samples": [],
        "degenerate_name_pseudonym_author_groups": 0,
    }
    assert payload["identity_resolution_accuracy_audit"]["gate_status"] == "pass"
    assert payload["identity_resolution_accuracy_audit"]["error_findings"] == []
    assert len(payload["identity_resolution_accuracy_audit"]["warning_findings"]) == 1
    warning = payload["identity_resolution_accuracy_audit"]["warning_findings"][0]
    assert warning["severity"] == "warning"
    assert warning["code"] == "identity_entity_unique_claim_gap"
    assert warning["entity_type"] == STRESS_DOCUMENT_INSTITUTION
    assert warning["count"] == 4
    assert warning["observed_count"] == 4
    assert warning["active_entities"] == 6
    assert warning["entity_unique_namespaces"] == ["ror_id"]
    assert warning["coverage_by_namespace"] == {
        "ror_id": {
            "claim_count": 8,
            "coverage_ratio": 0.333333,
            "distinct_values": 2,
            "entities_with_claim": 2,
        }
    }
    identity_summary = payload["identity_resolution_accuracy_audit"]["summary"]
    assert identity_summary["types_without_contract"] == 0
    assert identity_summary["types_with_unmerged_near_duplicates"] == 0
    assert set(payload["projection"]["projection_stage_timings_sec"]) >= {
        "prepare_entity_stage",
        "prepare_membership_stage",
        "prepare_degree_stage",
        "insert_nodes",
        "prepare_node_stage",
        "insert_edges",
        "count_nodes",
        "count_edges",
        "count_communities",
        "count_relationship_pairs",
    }
    assert all(
        value >= 0 for value in payload["projection"]["projection_stage_timings_sec"].values()
    )
    assert payload["audit"]["gate_status"] == "pass"
    assert payload["audit"]["error_findings"] == []
    assert payload["audit"]["warning_findings"] == []
    expected_relationship_timings = {
        "totals",
        "integrity",
        "contribution_integrity",
        "support_distribution",
        "contributions_by_projector_and_type",
        "high_support_samples",
    }
    assert set(payload["audit"]["relationship_stage_timings_sec"]) >= expected_relationship_timings
    relationship_timings = payload["audit"]["relationship_stage_timings_sec"]
    assert all(value >= 0 for value in relationship_timings.values())
    support_distribution = payload["audit"]["relationship_support_distribution"]
    assert support_distribution["total_edges"] >= 21
    assert support_distribution["supported_edges"] == support_distribution["total_edges"]
    assert support_distribution["unsupported_edges"] == 0
    assert payload["storage"]["database_bytes"] > 0
    entity_storage = payload["storage"]["tables"]["entities"]
    assert entity_storage["bytes"] > 0
    assert entity_storage["heap_bytes"] > 0
    assert entity_storage["row_count"] > 0
    assert entity_storage["bytes_per_row"] is not None
    assert payload["storage"]["tables"]["entity_resolution_candidates"]["bytes"] >= 0
    assert payload["storage"]["top_tables"]
    assert payload["storage"]["top_indexes"]
    assert {"table", "index", "bytes", "mib"} <= set(payload["storage"]["top_indexes"][0])
    assert set(payload["stage_timings_sec"]) >= {
        "baseline_active_counts",
        "fixture",
        "resolution",
        "network_projection_materialization",
        "network_projection_validation",
        "fixture_scope_validation",
        "commit_before_audit",
        "e2e_path_audit",
        "identity_resolution_accuracy_audit",
        "semantic_scope_validation",
        "unstructured_scope_validation",
        "resolution_fidelity_validation",
        "storage_footprint",
        "active_counts",
        "gate_evaluation",
    }
    assert all(value >= 0 for value in payload["stage_timings_sec"].values())

    resolution_counts = {row["entity_type"]: row["counts"] for row in payload["resolution"]}
    assert resolution_counts[STRESS_AUTHOR]["auto_merge"] == 7
    assert resolution_counts[STRESS_PUBLICATION]["auto_merge"] >= 2
    assert resolution_counts[STRESS_PUBLICATION]["cannot_link"] == 0
    assert resolution_counts[STRESS_INSTITUTION]["auto_merge"] == 2
    assert all(row["counts"]["candidates_stored"] == 0 for row in payload["resolution"])
    assert all(row["counts"]["candidates_compacted"] == 0 for row in payload["resolution"])
    assert {
        row["candidate_summary"]["hard_identifier"].get("candidate_persistence")
        for row in payload["resolution"]
    } <= {"preflight_only", "transient_decision_inputs", None}

    resolution_timings = {
        row["entity_type"]: row["stage_timings_sec"] for row in payload["resolution"]
    }
    assert set(resolution_timings[STRESS_AUTHOR]) >= {
        "identifier_claim_backfill",
        "candidate_build",
        "decision_write",
        "graph_revision_compile",
        "graph_revision_compile.membership_apply",
        "candidate_compaction",
        "run_completion",
        "graph_revision_activation",
        "graph_revision_activation.read_model.total",
        "graph_revision_activation.metadata_refresh",
        "graph_revision_activation.network_projection_invalidation",
        "total",
    }
    author_row = next(row for row in payload["resolution"] if row["entity_type"] == STRESS_AUTHOR)
    assert author_row["graph_revision_membership_apply_strategy"] == "decision_disjoint_pairs"
    assert set(author_row["graph_revision_compile_stage_timings_sec"]) >= {
        "ensure_baseline",
        "revision_manifest",
        "revision_insert",
        "membership_apply",
        "membership_count",
        "graph_signature",
        "total",
    }
    assert all(
        isinstance(value, float) and value >= 0
        for timings in resolution_timings.values()
        for value in timings.values()
    )
