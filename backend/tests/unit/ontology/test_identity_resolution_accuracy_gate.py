from backend.modules.ontology.identity_resolution.auditing.accuracy_gate import (
    identity_accuracy_findings,
)


def test_identity_accuracy_findings_warns_on_entity_unique_claim_gaps() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "author",
                "active_entities": 10,
                "contract": {
                    "strategy": "deterministic_only",
                    "identifier_role_config": {
                        "namespaces": [
                            {
                                "namespace": "openalex_author_id",
                                "role": "entity_unique",
                            },
                            {"namespace": "display_name", "role": "weak_signal"},
                        ]
                    },
                    "hard_identifier_namespaces": ["orcid"],
                },
                "identifier_claim_coverage": {
                    "openalex_author_id": {
                        "claim_count": 14,
                        "coverage_ratio": 0.7,
                        "distinct_values": 7,
                        "entities_with_claim": 7,
                    }
                },
                "why_not_merged": [
                    {"reason": "missing_entity_unique_claims", "count": 3},
                ],
            }
        ]
    )

    assert findings == [
        {
            "severity": "warning",
            "code": "identity_entity_unique_claim_gap",
            "message": (
                "Active entities are missing contract-defined "
                "entity-unique identifier claims."
            ),
            "entity_type": "author",
            "count": 3,
            "observed_count": 3,
            "active_entities": 10,
            "missing_ratio": 0.3,
            "observed_missing_ratio": 0.3,
            "entity_unique_namespaces": ["openalex_author_id", "orcid"],
            "coverage_by_namespace": {
                "openalex_author_id": {
                    "claim_count": 14,
                    "coverage_ratio": 0.7,
                    "distinct_values": 7,
                    "entities_with_claim": 7,
                },
                "orcid": {
                    "claim_count": 0,
                    "coverage_ratio": 0.0,
                    "distinct_values": 0,
                    "entities_with_claim": 0,
                },
            },
            "breakdown": {},
            "samples": [],
        }
    ]


def test_identity_accuracy_findings_uses_contract_namespaces_when_sources_are_empty() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "person",
                "active_entities": 1,
                "contract": {
                    "strategy": "deterministic_only",
                    "hard_identifier_namespaces": ["orcid"],
                },
                "source_mappings": {"expected_identifier_namespaces": []},
                "why_not_merged": [
                    {"reason": "missing_entity_unique_claims", "count": 1},
                ],
            }
        ]
    )

    assert findings[0]["entity_unique_namespaces"] == ["orcid"]
    assert findings[0]["coverage_by_namespace"] == {
        "orcid": {
            "claim_count": 0,
            "coverage_ratio": 0.0,
            "distinct_values": 0,
            "entities_with_claim": 0,
        }
    }


def test_identity_accuracy_findings_classifies_scoped_missing_claims_as_info() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "author",
                "active_entities": 10,
                "contract": {
                    "strategy": "deterministic_only",
                    "identifier_role_config": {
                        "namespaces": [
                            {
                                "namespace": "openalex_author_id",
                                "role": "entity_unique",
                            }
                        ]
                    },
                },
                "identifier_claim_coverage": {},
                "why_not_merged": [
                    {
                        "reason": "missing_entity_unique_claims",
                        "count": 3,
                        "warning_count": 0,
                        "breakdown": {
                            "missing_entities": 3,
                            "source_mapping_entities": 3,
                            "scoped_unresolved_target_entities": 3,
                            "source_mapping_composite_key_entities": 0,
                            "source_mapping_unexplained_entities": 0,
                            "document_entities": 0,
                            "semantic_or_unscoped_entities": 0,
                        },
                    },
                ],
            }
        ]
    )

    assert findings == [
        {
            "severity": "info",
            "code": "identity_entity_unique_claim_gap",
            "message": (
                "Active entities are missing contract-defined "
                "entity-unique identifier claims."
            ),
            "entity_type": "author",
            "count": 3,
            "observed_count": 3,
            "active_entities": 10,
            "missing_ratio": 0.3,
            "observed_missing_ratio": 0.3,
            "entity_unique_namespaces": ["openalex_author_id"],
            "coverage_by_namespace": {
                "openalex_author_id": {
                    "claim_count": 0,
                    "coverage_ratio": 0.0,
                    "distinct_values": 0,
                    "entities_with_claim": 0,
                }
            },
            "breakdown": {
                "missing_entities": 3,
                "source_mapping_entities": 3,
                "scoped_unresolved_target_entities": 3,
                "source_mapping_composite_key_entities": 0,
                "source_mapping_unexplained_entities": 0,
                "document_entities": 0,
                "semantic_or_unscoped_entities": 0,
            },
            "samples": [],
        }
    ]


def test_identity_accuracy_findings_fail_on_unapplied_non_person_authority_claims() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "institution",
                "active_entities": 2,
                "contract": {"hard_identifier_namespaces": ["ror_id"]},
                "document_authority_enrichment": {
                    "requested_namespaces": ["ror_id"],
                    "local_authority_readiness": {
                        "person_like_entity_type": False,
                        "groups_with_local_authority_candidates": 1,
                        "entities_with_local_authority_candidates": 2,
                        "single_local_authority_candidate_groups": 1,
                        "single_local_authority_candidate_entities": 2,
                        "policy_eligible_single_candidate_groups": 1,
                        "policy_eligible_single_candidate_entities": 2,
                        "policy_blocked_reason": None,
                    },
                    "groups": [
                        {
                            "canonical_name": "University of Chicago",
                            "local_authority_candidate_count": 1,
                        }
                    ],
                },
                "why_not_merged": [],
            }
        ]
    )

    assert findings == [
        {
            "severity": "error",
            "code": "identity_document_authority_claims_unapplied",
            "message": (
                "Document entities have deterministic non-person local authority "
                "identifier claims available but not applied."
            ),
            "entity_type": "institution",
            "count": 2,
            "groups": 1,
            "requested_namespaces": ["ror_id"],
            "samples": [
                {
                    "canonical_name": "University of Chicago",
                    "local_authority_candidate_count": 1,
                }
            ],
        }
    ]


def test_identity_accuracy_findings_does_not_fail_person_authority_candidates() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "author",
                "active_entities": 2,
                "contract": {"hard_identifier_namespaces": ["orcid"]},
                "document_authority_enrichment": {
                    "requested_namespaces": ["orcid"],
                    "local_authority_readiness": {
                        "person_like_entity_type": True,
                        "groups_with_local_authority_candidates": 1,
                        "entities_with_local_authority_candidates": 2,
                        "single_local_authority_candidate_groups": 1,
                        "single_local_authority_candidate_entities": 2,
                        "policy_eligible_single_candidate_groups": 0,
                        "policy_eligible_single_candidate_entities": 0,
                        "policy_blocked_reason": "person_like_entity_type",
                    },
                    "groups": [
                        {
                            "canonical_name": "Ada Lovelace",
                            "local_authority_candidate_count": 1,
                        }
                    ],
                },
                "why_not_merged": [],
            }
        ]
    )

    assert findings == []


def test_identity_accuracy_findings_reports_document_authority_source_gaps() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "organization",
                "active_entities": 3,
                "contract": {"hard_identifier_namespaces": ["ror_id"]},
                "document_authority_enrichment": {
                    "requested_namespaces": ["ror_id"],
                    "total_missing_document_entities": 3,
                    "local_authority_readiness": {
                        "person_like_entity_type": False,
                        "policy_eligible_single_candidate_groups": 0,
                        "policy_eligible_single_candidate_entities": 0,
                    },
                    "action_summary": {
                        "primary_action": "enrich_external_authority_claims",
                    },
                    "groups": [{"canonical_name": "Novo Nordisk"}],
                },
                "document_context_identifier_claims": {
                    "specs": 0,
                    "by_entity_type": [],
                },
                "why_not_merged": [],
            }
        ]
    )

    assert findings == [
        {
            "severity": "info",
            "code": "identity_document_authority_source_gap",
            "message": (
                "Document entities need source-defined authority coverage before "
                "deterministic identifier claims can be applied."
            ),
            "entity_type": "organization",
            "count": 3,
            "requested_namespaces": ["ror_id"],
            "source_context_gaps": {
                "has_specs": False,
                "specs": 0,
                "no_source_context_spec_entities": 3,
                "no_source_fact_row_entities": 0,
                "source_name_mismatch_entities": 0,
                "unique_source_context_match_entities": 0,
                "ambiguous_source_context_match_entities": 0,
                "invalid_source_context_identifier_entities": 0,
                "unknown_source_context_entities": 0,
                "work_ids_truncated": False,
            },
            "action_summary": {
                "primary_action": "enrich_external_authority_claims",
            },
            "samples": [{"canonical_name": "Novo Nordisk"}],
        }
    ]


def test_identity_accuracy_findings_splits_warning_and_info_claim_gaps() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "institution",
                "active_entities": 10,
                "contract": {"hard_identifier_namespaces": ["ror_id"]},
                "identifier_claim_coverage": {},
                "why_not_merged": [
                    {
                        "reason": "missing_entity_unique_claims",
                        "count": 4,
                        "warning_count": 1,
                        "breakdown": {
                            "missing_entities": 4,
                            "source_mapping_entities": 1,
                            "scoped_unresolved_target_entities": 0,
                            "source_mapping_composite_key_entities": 0,
                            "source_mapping_unexplained_entities": 1,
                            "document_entities": 3,
                            "semantic_or_unscoped_entities": 0,
                        },
                    },
                ],
            }
        ]
    )

    assert [item["severity"] for item in findings] == ["warning", "info"]
    assert [item["count"] for item in findings] == [1, 3]
    assert [item["observed_count"] for item in findings] == [4, 4]


def test_identity_accuracy_findings_can_fail_document_claim_gaps() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "organization",
                "active_entities": 3,
                "contract": {"strategy": "probabilistic_auto"},
                "identifier_claim_coverage": {},
                "why_not_merged": [
                    {
                        "reason": "missing_entity_unique_claims",
                        "count": 3,
                        "warning_count": 0,
                        "breakdown": {
                            "missing_entities": 3,
                            "source_mapping_entities": 0,
                            "scoped_unresolved_target_entities": 0,
                            "source_mapping_composite_key_entities": 0,
                            "source_mapping_unexplained_entities": 0,
                            "document_entities": 3,
                            "semantic_or_unscoped_entities": 0,
                        },
                    },
                ],
            }
        ],
        document_claim_gap_severity="error",
    )

    assert findings == [
        {
            "severity": "error",
            "code": "identity_entity_unique_claim_gap",
            "message": (
                "Active entities are missing contract-defined "
                "entity-unique identifier claims."
            ),
            "entity_type": "organization",
            "count": 3,
            "observed_count": 3,
            "active_entities": 3,
            "missing_ratio": 1.0,
            "observed_missing_ratio": 1.0,
            "entity_unique_namespaces": [],
            "coverage_by_namespace": {},
            "breakdown": {
                "missing_entities": 3,
                "source_mapping_entities": 0,
                "scoped_unresolved_target_entities": 0,
                "source_mapping_composite_key_entities": 0,
                "source_mapping_unexplained_entities": 0,
                "document_entities": 3,
                "semantic_or_unscoped_entities": 0,
            },
            "samples": [],
        }
    ]


def test_identity_accuracy_findings_splits_strict_document_and_info_claim_gaps() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "institution",
                "active_entities": 6,
                "contract": {"hard_identifier_namespaces": ["ror_id"]},
                "identifier_claim_coverage": {},
                "why_not_merged": [
                    {
                        "reason": "missing_entity_unique_claims",
                        "count": 5,
                        "warning_count": 0,
                        "breakdown": {
                            "missing_entities": 5,
                            "source_mapping_entities": 0,
                            "scoped_unresolved_target_entities": 0,
                            "source_mapping_composite_key_entities": 0,
                            "source_mapping_unexplained_entities": 0,
                            "document_entities": 2,
                            "semantic_or_unscoped_entities": 3,
                        },
                    },
                ],
            }
        ],
        document_claim_gap_severity="error",
    )

    assert [item["severity"] for item in findings] == ["info", "error"]
    assert [item["count"] for item in findings] == [3, 2]
    assert all(item["observed_count"] == 5 for item in findings)


def test_identity_accuracy_findings_fail_on_unsafe_accepted_decisions() -> None:
    findings = identity_accuracy_findings(
        [
            {
                "entity_type": "author",
                "active_entities": 2,
                "contract": {"strategy": "deterministic_only"},
                "why_not_merged": [],
                "decision_quality": {
                    "unsafe_accepted_non_contract": 1,
                    "accepted_unprotected_non_contract": 0,
                    "accepted_person_like_non_contract": 1,
                    "unsafe_accepted_samples": [
                        {
                            "decision_id": "decision-1",
                            "source_kind": "agent_candidate",
                            "source_name": "Jane Doe",
                            "candidate_name": "Jane Doe",
                        }
                    ],
                },
            }
        ]
    )

    assert findings == [
        {
            "severity": "error",
            "code": "identity_resolution_unsafe_accepted_decisions",
            "message": (
                "Accepted resolution decisions include non-contract-backed "
                "merges that are not safe for automatic identity resolution."
            ),
            "entity_type": "author",
            "count": 1,
            "accepted_unprotected_non_contract": 0,
            "accepted_person_like_non_contract": 1,
            "samples": [
                {
                    "decision_id": "decision-1",
                    "source_kind": "agent_candidate",
                    "source_name": "Jane Doe",
                    "candidate_name": "Jane Doe",
                }
            ],
        }
    ]
