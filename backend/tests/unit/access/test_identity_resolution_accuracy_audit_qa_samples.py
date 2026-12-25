from backend.modules.ontology.identity_resolution.auditing.accuracy_reasons import why_not_merged


def test_accuracy_audit_reports_reviews_as_uncapped_candidates() -> None:
    # Review candidates are the complete, uncapped set now -- there is no
    # "bounded QA sample" classification. They are always reported as review
    # candidates regardless of qa_sample_size.
    row = {
        "active_entities": 105,
        "contract": {
            "strategy": "probabilistic_auto",
            "qa_sample_size": 5,
        },
        "source_mappings": {},
        "latest_run": {
            "counts": {
                "review_total": 100,
                "review": 100,
                "review_samples_stored": 100,
                "candidates_stored": 100,
            },
            "metadata_json": {
                "candidate_storage_policy": {
                    "mode": "aggregate_first",
                    "persist_review_samples": True,
                },
            },
        },
    }

    reasons = why_not_merged(row, {})

    assert {"reason": "latest_run_review_candidates", "count": 100} in reasons
    assert {"reason": "latest_run_qa_review_samples", "count": 100} not in reasons
