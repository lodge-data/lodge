from __future__ import annotations

from backend.modules.ontology.identity_resolution.auditing.accuracy_summary import (
    identity_accuracy_summary,
)


def test_identity_accuracy_summary_rolls_up_entity_unique_claim_gaps() -> None:
    summary = identity_accuracy_summary(
        [
            {
                "entity_type": "author",
                "active_entities": 10,
                "contract": {
                    "strategy": "deterministic_only",
                    "source_defined": True,
                    "identifier_role_config": {
                        "namespaces": [
                            {"namespace": "openalex_author_id", "role": "weak_signal"},
                            {"namespace": "orcid", "role": "entity_unique"},
                        ]
                    },
                },
                "why_not_merged": [
                    {"reason": "missing_entity_unique_claims", "count": 4},
                ],
            },
            {
                "entity_type": "institution",
                "active_entities": 5,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "why_not_merged": [
                    {"reason": "missing_entity_unique_claims", "count": 1},
                ],
            },
            {
                "entity_type": "trial_evidence",
                "active_entities": 3,
                "contract": {"strategy": "disabled", "source_defined": True},
                "why_not_merged": [
                    {"reason": "strategy_disabled", "count": 3},
                    {"reason": "no_entity_unique_evidence_path", "count": 3},
                ],
            },
        ]
    )

    assert summary["types_with_entity_unique_claim_gaps"] == 2
    assert summary["entity_unique_claim_gap_entities"] == 5
    assert summary["entity_unique_claim_gap_by_type"] == [
        {
            "entity_type": "author",
            "count": 4,
            "warning_count": 4,
            "info_count": 0,
            "active_entities": 10,
            "strategy": "deterministic_only",
            "entity_unique_namespaces": ["orcid"],
            "weak_signal_namespaces": ["openalex_author_id"],
        },
        {
            "entity_type": "institution",
            "count": 1,
            "warning_count": 1,
            "info_count": 0,
            "active_entities": 5,
            "strategy": "deterministic_only",
            "entity_unique_namespaces": [],
            "weak_signal_namespaces": [],
        },
    ]
    assert summary["types_with_entity_unique_claim_warning_gaps"] == 2
    assert summary["entity_unique_claim_warning_gap_entities"] == 5
    assert summary["types_with_entity_unique_claim_info_gaps"] == 0
    assert summary["entity_unique_claim_info_gap_entities"] == 0


def test_identity_accuracy_summary_splits_entity_unique_claim_gap_severity() -> None:
    summary = identity_accuracy_summary(
        [
            {
                "entity_type": "author",
                "active_entities": 10,
                "contract": {
                    "strategy": "deterministic_only",
                    "identifier_role_config": {
                        "namespaces": [
                            {"namespace": "openalex_author_id", "role": "entity_unique"},
                        ]
                    },
                },
                "why_not_merged": [
                    {
                        "reason": "missing_entity_unique_claims",
                        "count": 7,
                        "warning_count": 2,
                    },
                ],
            },
            {
                "entity_type": "institution",
                "active_entities": 5,
                "contract": {"strategy": "deterministic_only"},
                "why_not_merged": [
                    {
                        "reason": "missing_entity_unique_claims",
                        "count": 3,
                        "warning_count": 0,
                    },
                ],
            },
        ]
    )

    assert summary["entity_unique_claim_gap_entities"] == 10
    assert summary["entity_unique_claim_warning_gap_entities"] == 2
    assert summary["entity_unique_claim_info_gap_entities"] == 8
    assert summary["types_with_entity_unique_claim_warning_gaps"] == 1
    assert summary["types_with_entity_unique_claim_info_gaps"] == 2
    assert summary["entity_unique_claim_warning_gap_by_type"] == [
        {
            "entity_type": "author",
            "count": 2,
            "warning_count": 2,
            "info_count": 5,
            "active_entities": 10,
            "strategy": "deterministic_only",
            "entity_unique_namespaces": ["openalex_author_id"],
            "weak_signal_namespaces": [],
        }
    ]
    assert summary["entity_unique_claim_info_gap_by_type"] == [
        {
            "entity_type": "author",
            "count": 5,
            "warning_count": 2,
            "info_count": 5,
            "active_entities": 10,
            "strategy": "deterministic_only",
            "entity_unique_namespaces": ["openalex_author_id"],
            "weak_signal_namespaces": [],
        },
        {
            "entity_type": "institution",
            "count": 3,
            "warning_count": 0,
            "info_count": 3,
            "active_entities": 5,
            "strategy": "deterministic_only",
            "entity_unique_namespaces": [],
            "weak_signal_namespaces": [],
        },
    ]


def test_identity_accuracy_summary_counts_review_candidates_as_unmerged() -> None:
    # The "bounded QA sample" classification is gone: every type with review
    # candidates is an unmerged-near-duplicate gap (reviews are the complete,
    # uncapped set now), and the qa_review_sample summary fields no longer exist.
    summary = identity_accuracy_summary(
        [
            {
                "entity_type": "organization",
                "active_entities": 100,
                "contract": {"strategy": "probabilistic_auto", "source_defined": True},
                "why_not_merged": [
                    {"reason": "latest_run_review_candidates", "count": 25},
                ],
            },
            {
                "entity_type": "person",
                "active_entities": 10,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "why_not_merged": [
                    {"reason": "latest_run_review_candidates", "count": 2},
                ],
            },
        ]
    )

    assert summary["types_with_unmerged_near_duplicates"] == 2
    assert "types_with_qa_review_samples" not in summary
    assert "qa_review_sample_entities" not in summary


def test_identity_accuracy_summary_rolls_up_document_authority_gap_actions() -> None:
    summary = identity_accuracy_summary(
        [
            {
                "entity_type": "organization",
                "active_entities": 3,
                "contract": {"strategy": "probabilistic_auto", "source_defined": True},
                "document_authority_enrichment": {
                    "total_missing_document_entities": 3,
                    "sampled_document_entities": 3,
                    "sampled_entities_in_groups": 3,
                    "source_rows_truncated": False,
                    "groups_truncated": False,
                    "local_authority_readiness": {
                        "person_like_entity_type": False,
                        "entities_without_local_authority_candidates": 3,
                        "ambiguous_local_authority_candidate_entities": 0,
                        "policy_eligible_single_candidate_entities": 0,
                        "policy_blocked_single_candidate_entities": 0,
                    },
                },
                "why_not_merged": [],
            },
            {
                "entity_type": "institution",
                "active_entities": 10,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "document_authority_enrichment": {
                    "total_missing_document_entities": 6,
                    "sampled_document_entities": 5,
                    "sampled_entities_in_groups": 4,
                    "source_rows_truncated": True,
                    "groups_truncated": True,
                    "local_authority_readiness": {
                        "person_like_entity_type": False,
                        "entities_without_local_authority_candidates": 1,
                        "ambiguous_local_authority_candidate_entities": 2,
                        "policy_eligible_single_candidate_entities": 1,
                        "policy_blocked_single_candidate_entities": 0,
                    },
                },
                "why_not_merged": [],
            },
            {
                "entity_type": "author",
                "active_entities": 2,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "document_authority_enrichment": {
                    "total_missing_document_entities": 2,
                    "sampled_document_entities": 2,
                    "sampled_entities_in_groups": 2,
                    "source_rows_truncated": False,
                    "groups_truncated": False,
                    "local_authority_readiness": {
                        "person_like_entity_type": True,
                        "entities_without_local_authority_candidates": 0,
                        "ambiguous_local_authority_candidate_entities": 0,
                        "policy_eligible_single_candidate_entities": 0,
                        "policy_blocked_single_candidate_entities": 2,
                    },
                },
                "why_not_merged": [],
            },
        ]
    )

    document_summary = summary["document_authority_gap_summary"]
    assert {
        key: document_summary[key]
        for key in (
            "types",
            "total_missing_document_entities",
            "sampled_document_entities",
            "entities_without_local_authority_candidates",
            "ambiguous_local_authority_candidate_entities",
            "policy_eligible_single_candidate_entities",
            "policy_blocked_single_candidate_entities",
            "truncated",
        )
    } == {
        "types": 3,
        "total_missing_document_entities": 11,
        "sampled_document_entities": 10,
        "entities_without_local_authority_candidates": 4,
        "ambiguous_local_authority_candidate_entities": 2,
        "policy_eligible_single_candidate_entities": 1,
        "policy_blocked_single_candidate_entities": 2,
        "truncated": True,
    }
    assert [item["entity_type"] for item in document_summary["by_type"]] == [
        "institution",
        "organization",
        "author",
    ]
    assert document_summary["by_type"][0]["person_like_entity_type"] is False
    assert document_summary["by_type"][2]["person_like_entity_type"] is True


def test_identity_accuracy_summary_rolls_up_decision_quality() -> None:
    summary = identity_accuracy_summary(
        [
            {
                "entity_type": "publication",
                "active_entities": 2,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "why_not_merged": [],
                "decision_quality": {
                    "accepted_total": 20,
                    "accepted_contract_backed": 18,
                    "accepted_review_backed": 2,
                    "accepted_non_contract": 2,
                    "unsafe_accepted_non_contract": 0,
                },
            },
            {
                "entity_type": "author",
                "active_entities": 2,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "why_not_merged": [],
                "decision_quality": {
                    "accepted_total": 1,
                    "accepted_contract_backed": 0,
                    "accepted_review_backed": 1,
                    "accepted_non_contract": 1,
                    "unsafe_accepted_non_contract": 1,
                },
            },
        ]
    )

    assert summary["accepted_resolution_decisions"] == 21
    assert summary["accepted_contract_backed_decisions"] == 18
    assert summary["accepted_review_backed_decisions"] == 3
    assert summary["accepted_non_contract_decisions"] == 3
    assert summary["unsafe_accepted_non_contract_decisions"] == 1
    assert summary["types_with_review_backed_decisions"] == 2
    assert summary["types_with_unsafe_accepted_decisions"] == 1
    assert summary["accepted_non_contract_decisions_by_type"] == [
        {
            "entity_type": "author",
            "accepted_non_contract": 1,
            "accepted_review_backed": 1,
            "unsafe_accepted_non_contract": 1,
        },
        {
            "entity_type": "publication",
            "accepted_non_contract": 2,
            "accepted_review_backed": 2,
            "unsafe_accepted_non_contract": 0,
        },
    ]
