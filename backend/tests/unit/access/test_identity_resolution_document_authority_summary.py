from __future__ import annotations

from backend.modules.ontology.identity_resolution.auditing.document_authority_summary import (
    document_authority_gap_rollup,
)


def test_document_authority_gap_rollup_includes_action_totals_by_type() -> None:
    summary = document_authority_gap_rollup(
        [
            {
                "entity_type": "author",
                "document_authority_enrichment": {
                    "total_missing_document_entities": 12,
                    "sampled_document_entities": 12,
                    "sampled_entities_in_groups": 8,
                    "source_rows_truncated": False,
                    "groups_truncated": True,
                    "local_authority_readiness": {
                        "person_like_entity_type": True,
                        "entities_without_local_authority_candidates": 10,
                        "ambiguous_local_authority_candidate_entities": 0,
                        "policy_eligible_single_candidate_entities": 0,
                        "policy_blocked_single_candidate_entities": 2,
                    },
                    "action_summary": {
                        "total_missing_document_entities": 12,
                        "accounted_document_entities": 12,
                        "unaccounted_document_entities": 0,
                        "automatic_claim_copy_entities": 0,
                        "source_context_repair_entities": 10,
                        "manual_or_external_resolution_entities": 12,
                        "person_like_policy_blocked_entities": 2,
                        "primary_action": "enrich_external_authority_claims",
                        "actions": [],
                    },
                },
            },
            {
                "entity_type": "institution",
                "document_authority_enrichment": {
                    "total_missing_document_entities": 3,
                    "sampled_document_entities": 3,
                    "sampled_entities_in_groups": 3,
                    "source_rows_truncated": False,
                    "groups_truncated": False,
                    "local_authority_readiness": {
                        "person_like_entity_type": False,
                        "entities_without_local_authority_candidates": 1,
                        "ambiguous_local_authority_candidate_entities": 1,
                        "policy_eligible_single_candidate_entities": 1,
                        "policy_blocked_single_candidate_entities": 0,
                    },
                    "action_summary": {
                        "total_missing_document_entities": 3,
                        "accounted_document_entities": 3,
                        "unaccounted_document_entities": 0,
                        "automatic_claim_copy_entities": 1,
                        "source_context_repair_entities": 0,
                        "manual_or_external_resolution_entities": 2,
                        "person_like_policy_blocked_entities": 0,
                        "primary_action": "backfill_local_authority_claims",
                        "actions": [],
                    },
                },
            },
        ]
    )

    assert summary["automatic_claim_copy_entities"] == 1
    assert summary["source_context_repair_entities"] == 10
    assert summary["manual_or_external_resolution_entities"] == 14
    assert summary["person_like_policy_blocked_entities"] == 2
    assert summary["unaccounted_document_entities"] == 0
    assert summary["truncated"] is True
    assert summary["by_type"][0]["entity_type"] == "author"
    assert summary["by_type"][0]["action_summary"]["primary_action"] == (
        "enrich_external_authority_claims"
    )


def test_document_authority_gap_rollup_classifies_source_context_gaps() -> None:
    summary = document_authority_gap_rollup(
        [
            _gap_row(
                "organization",
                missing=3,
                diagnostics={"specs": 0, "by_entity_type": []},
            ),
            _gap_row(
                "institution",
                missing=6,
                diagnostics={
                    "specs": 2,
                    "by_entity_type": [
                        {
                            "target_entity_type": "institution",
                            "specs": 2,
                            "eligible_specs": 0,
                            "ineligible_specs": 2,
                            "document_entities_with_work_context": 6,
                            "source_fact_rows": 0,
                            "missing_contexts_without_work_candidates": 4,
                            "missing_contexts_with_work_candidates": 1,
                            "unique_context_matches": 0,
                            "ambiguous_context_matches": 0,
                            "invalid_identifier_value_matches": 0,
                            "work_ids_truncated": True,
                        }
                    ],
                },
            ),
            _gap_row(
                "author",
                missing=2,
                diagnostics={
                    "specs": 1,
                    "by_entity_type": [
                        {
                            "target_entity_type": "author",
                            "specs": 1,
                            "eligible_specs": 1,
                            "ineligible_specs": 0,
                            "document_entities_with_work_context": 2,
                            "source_fact_rows": 6,
                            "missing_contexts_without_work_candidates": 0,
                            "missing_contexts_with_work_candidates": 2,
                            "unique_context_matches": 0,
                            "ambiguous_context_matches": 0,
                            "invalid_identifier_value_matches": 0,
                            "work_ids_truncated": False,
                        }
                    ],
                },
            ),
        ]
    )

    assert summary["source_context_gap_summary"] == {
        "no_source_context_spec_entities": 3,
        "no_source_fact_row_entities": 4,
        "source_name_mismatch_entities": 3,
        "unique_source_context_match_entities": 0,
        "ambiguous_source_context_match_entities": 0,
        "invalid_source_context_identifier_entities": 0,
        "unknown_source_context_entities": 1,
        "types_with_source_context_specs": 2,
        "types_without_source_context_specs": 1,
        "truncated": True,
        "by_reason": [
            {
                "reason": "no_source_fact_row_entities",
                "entities": 4,
                "entity_types": ["institution"],
            },
            {
                "reason": "no_source_context_spec_entities",
                "entities": 3,
                "entity_types": ["organization"],
            },
            {
                "reason": "source_name_mismatch_entities",
                "entities": 3,
                "entity_types": ["institution", "author"],
            },
            {
                "reason": "unknown_source_context_entities",
                "entities": 1,
                "entity_types": ["institution"],
            },
        ],
    }
    assert summary["by_type"][0]["source_context_gaps"][
        "no_source_fact_row_entities"
    ] == 4
    assert summary["by_type"][0]["primary_source_context_gap"] == (
        "no_source_fact_row_entities"
    )
    assert summary["by_type"][1]["source_context_gaps"][
        "no_source_context_spec_entities"
    ] == 3
    assert summary["by_type"][1]["primary_source_context_gap"] == (
        "no_source_context_spec_entities"
    )
    assert summary["by_type"][2]["source_context_gaps"][
        "source_name_mismatch_entities"
    ] == 2
    assert summary["by_type"][2]["primary_source_context_gap"] == (
        "source_name_mismatch_entities"
    )


def _gap_row(
    entity_type: str,
    *,
    missing: int,
    diagnostics: dict,
) -> dict:
    return {
        "entity_type": entity_type,
        "document_authority_enrichment": {
            "total_missing_document_entities": missing,
            "sampled_document_entities": missing,
            "sampled_entities_in_groups": missing,
            "source_rows_truncated": False,
            "groups_truncated": False,
            "local_authority_readiness": {
                "person_like_entity_type": entity_type == "author",
                "entities_without_local_authority_candidates": missing,
                "ambiguous_local_authority_candidate_entities": 0,
                "policy_eligible_single_candidate_entities": 0,
                "policy_blocked_single_candidate_entities": 0,
            },
        },
        "document_context_identifier_claims": diagnostics,
    }
