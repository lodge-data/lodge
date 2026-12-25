"""Maintenance policy for committed ontology scale harness runs."""

from __future__ import annotations

from typing import Any

DEFAULT_AUDIT_STORAGE_MAINTENANCE_MIN_ROWS: int | None = 50_000


def should_run_audit_storage_maintenance(
    *,
    min_rows: int | None,
    fixture: dict[str, Any],
) -> bool:
    if min_rows is None:
        return False
    if min_rows <= 0:
        return True
    return audit_storage_maintenance_row_estimate(fixture) >= min_rows


def audit_storage_maintenance_row_estimate(fixture: dict[str, Any]) -> int:
    counts = dict(fixture.get("counts") or {})
    estimate = sum(int(counts.get(key) or 0) for key in ("entities", "relationships"))
    semantic_fact_lift = dict(fixture.get("semantic_fact_lift") or {})
    estimate += int(semantic_fact_lift.get("fact_rows") or 0)
    unstructured_documents = dict(fixture.get("unstructured_documents") or {})
    estimate += sum(
        int(unstructured_documents.get(key) or 0)
        for key in (
            "documents",
            "chunks",
            "canonical_entities",
            "entity_contributions",
            "entity_document_contributions",
            "identifier_claims",
            "relationships",
            "relationship_contributions",
        )
    )
    return estimate
