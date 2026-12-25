from __future__ import annotations

from backend.modules.ontology.identity_resolution.auditing.accuracy_summary import (
    identity_accuracy_summary,
)


def test_identity_accuracy_summary_rolls_up_document_context_identifier_matches() -> None:
    summary = identity_accuracy_summary(
        [
            {
                "entity_type": "author",
                "active_entities": 10,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "document_context_identifier_claims": {
                    "by_entity_type": [
                        {
                            "target_entity_type": "author",
                            "document_entities_with_work_context": 12,
                            "unique_context_matches": 4,
                            "ambiguous_context_matches": 1,
                            "missing_context_matches": 7,
                            "missing_contexts_with_work_candidates": 6,
                            "missing_contexts_without_work_candidates": 1,
                            "invalid_identifier_value_matches": 0,
                            "source_fact_rows": 80,
                            "rows_with_target_id": 78,
                            "rows_with_target_name": 80,
                            "candidate_rows_with_id_and_name": 70,
                            "distinct_work_ids": 9,
                            "work_ids_evaluated": 9,
                            "work_ids_truncated": False,
                            "specs": 3,
                        }
                    ],
                    "by_spec": [
                        _spec(
                            "author",
                            20,
                            20,
                            20,
                            20,
                            [
                                _sample(
                                    "doc-author-1",
                                    "Ada L.",
                                    "Ada Lovelace",
                                    "A1",
                                ),
                                _sample(
                                    "doc-author-2",
                                    "Grace H.",
                                    "Grace Hopper",
                                    "A2",
                                ),
                            ],
                        ),
                        _spec("author", 60, 58, 60, 50, [], ambiguous=1),
                        _spec("author", 5, 0, 5, 0, []),
                    ],
                },
                "why_not_merged": [],
            },
            {
                "entity_type": "institution",
                "active_entities": 5,
                "contract": {"strategy": "deterministic_only", "source_defined": True},
                "document_context_identifier_claims": {
                    "by_entity_type": [
                        {
                            "target_entity_type": "institution",
                            "document_entities_with_work_context": 3,
                            "unique_context_matches": 2,
                            "ambiguous_context_matches": 0,
                            "missing_context_matches": 1,
                            "missing_contexts_with_work_candidates": 0,
                            "missing_contexts_without_work_candidates": 1,
                            "invalid_identifier_value_matches": 1,
                            "source_fact_rows": 12,
                            "rows_with_target_id": 11,
                            "rows_with_target_name": 12,
                            "candidate_rows_with_id_and_name": 10,
                            "distinct_work_ids": 3,
                            "work_ids_evaluated": 2,
                            "work_ids_truncated": True,
                            "specs": 1,
                        }
                    ],
                    "by_spec": [
                        _spec(
                            "institution",
                            12,
                            11,
                            10,
                            10,
                            [
                                _sample(
                                    "doc-institution-1",
                                    "MIT",
                                    "Massachusetts Institute of Technology",
                                    "I1",
                                )
                            ],
                            unique=2,
                        ),
                    ],
                },
                "why_not_merged": [],
            },
        ]
    )

    context_summary = summary["document_context_identifier_summary"]
    assert (
        context_summary["types"],
        context_summary["document_entities_with_work_context"],
        context_summary["unique_context_matches"],
        context_summary["missing_contexts_with_work_candidates"],
        context_summary["missing_contexts_without_work_candidates"],
        context_summary["candidate_rows_with_id_and_name"],
        context_summary["specs_evaluated"],
        context_summary["eligible_specs"],
        context_summary["ineligible_specs"],
        context_summary["candidate_rows_missing_target_name"],
    ) == (2, 15, 6, 6, 2, 80, 4, 4, 0, 9)
    assert (
        context_summary["specs_with_source_rows_but_no_target_ids"],
        context_summary["specs_with_candidate_rows"],
        context_summary["specs_with_candidate_name_mismatches"],
        context_summary["candidate_name_mismatch_samples"],
        context_summary["specs_with_unique_context_matches"],
        context_summary["specs_with_ambiguous_context_matches"],
        context_summary["specs_with_candidate_rows_but_no_context_matches"],
    ) == (1, 3, 2, 3, 1, 1, 1)
    assert context_summary["context_match_coverage_ratio"] == 0.4
    assert context_summary["truncated"] is True

    author, institution = context_summary["by_type"]
    assert author["entity_type"] == "author"
    assert author["missing_contexts_with_work_candidates"] == 6
    author_details = author["candidate_name_mismatch_sample_details"]
    assert [item["entity_id"] for item in author_details] == [
        "doc-author-1",
        "doc-author-2",
    ]
    assert author_details[0]["candidate_samples"][0] == {
        "matched_name": "Ada Lovelace",
        "raw_value": "A1",
        "normalized_value": "A1",
        "fact_row_key": "doc-author-1-row",
    }
    assert institution["entity_type"] == "institution"
    global_details = context_summary["candidate_name_mismatch_sample_details"]
    assert [(item["entity_type"], item["entity_id"]) for item in global_details] == [
        ("author", "doc-author-1"),
        ("author", "doc-author-2"),
        ("institution", "doc-institution-1"),
    ]
    assert global_details[-1]["candidate_samples"][0]["fact_row_key"] == (
        "doc-institution-1-row"
    )


def _spec(
    entity_type: str,
    source_rows: int,
    rows_with_id: int,
    rows_with_name: int,
    candidate_rows: int,
    samples: list[dict[str, object]],
    *,
    unique: int = 0,
    ambiguous: int = 0,
) -> dict[str, object]:
    return {
        "target_entity_type": entity_type,
        "source_fact_rows": source_rows,
        "rows_with_target_id": rows_with_id,
        "rows_with_target_name": rows_with_name,
        "candidate_rows_with_id_and_name": candidate_rows,
        "unique_context_matches": unique,
        "ambiguous_context_matches": ambiguous,
        "eligible_for_backfill": True,
        "candidate_name_mismatch_samples": samples,
    }


def _sample(
    entity_id: str,
    canonical_name: str,
    matched_name: str,
    value: str,
) -> dict[str, object]:
    return {
        "entity_id": entity_id,
        "canonical_name": canonical_name,
        "candidate_samples": [
            {
                "matched_name": matched_name,
                "raw_value": value,
                "normalized_value": value,
                "fact_row_key": f"{entity_id}-row",
            }
        ],
    }
