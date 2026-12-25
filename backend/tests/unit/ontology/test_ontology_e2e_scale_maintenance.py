from backend.modules.ontology.e2e_scale.maintenance import (
    DEFAULT_AUDIT_STORAGE_MAINTENANCE_MIN_ROWS,
    audit_storage_maintenance_row_estimate,
    should_run_audit_storage_maintenance,
)


def test_audit_storage_maintenance_uses_fixture_row_threshold() -> None:
    fixture = {
        "counts": {"entities": 10, "relationships": 20},
        "semantic_fact_lift": {"fact_rows": 30},
        "unstructured_documents": {
            "documents": 5,
            "chunks": 5,
            "canonical_entities": 4,
            "entity_contributions": 6,
            "entity_document_contributions": 5,
            "identifier_claims": 3,
            "relationships": 2,
            "relationship_contributions": 2,
        },
    }

    assert audit_storage_maintenance_row_estimate(fixture) == 92
    assert (
        should_run_audit_storage_maintenance(
            min_rows=DEFAULT_AUDIT_STORAGE_MAINTENANCE_MIN_ROWS,
            fixture=fixture,
        )
        is False
    )
    assert should_run_audit_storage_maintenance(min_rows=0, fixture=fixture) is True
    assert should_run_audit_storage_maintenance(min_rows=92, fixture=fixture) is True
    assert should_run_audit_storage_maintenance(min_rows=None, fixture=fixture) is False
