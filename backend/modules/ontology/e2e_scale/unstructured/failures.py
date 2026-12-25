"""Failure formatting for unstructured ontology scale validation."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.e2e_scale.unstructured.claims import (
    document_hard_identifier_claim_failures,
)
from backend.modules.ontology.e2e_scale.unstructured.context import (
    document_source_context_identifier_failures,
)
from backend.modules.ontology.e2e_scale.unstructured.entity_integrity import (
    document_entity_integrity_failures,
)
from backend.modules.ontology.e2e_scale.unstructured.queue import (
    document_entity_execution_queue_failures,
)

_RELATIONSHIP_FAILURES: tuple[tuple[str, str], ...] = (
    ("document_relationship_unbound_contributions", "unbound document relationship contribution"),
    (
        "document_relationship_missing_relationships",
        "document relationship contribution pointing at missing edge",
    ),
    (
        "document_relationship_missing_source_locators",
        "document relationship contribution missing source locator",
    ),
    (
        "document_relationship_missing_evidence_locators",
        "document relationship contribution missing evidence locator",
    ),
    (
        "document_relationship_missing_or_archived_endpoints",
        "document relationship contribution missing or archived endpoint",
    ),
    (
        "document_relationship_read_model_endpoint_mismatches",
        "document relationship read-model endpoint mismatch",
    ),
    (
        "document_relationship_read_model_source_mismatches",
        "document relationship read-model source mismatch",
    ),
    (
        "document_relationship_missing_source_documents",
        "document relationship contribution missing source document",
    ),
    (
        "document_relationship_missing_evidence_chunks",
        "document relationship contribution missing evidence chunk",
    ),
    (
        "document_relationship_endpoint_source_document_mismatches",
        "document relationship endpoint missing from source document",
    ),
    ("document_relationship_self_loops", "document relationship self-loop"),
)


def unstructured_scope_failures(validation: dict[str, Any] | None) -> list[str]:
    if not validation or not validation.get("enabled"):
        return []
    failures: list[str] = []
    cross_document = int(
        validation.get("cross_document_same_name_merges_without_hard_ids") or 0
    )
    if cross_document:
        failures.append(
            "document projection has "
            f"{cross_document} cross-document same-name merge(s) without hard identifiers"
        )
    same_document_duplicates = int(
        validation.get("same_document_non_person_duplicate_blocks") or 0
    )
    if same_document_duplicates:
        failures.append(
            "document projection has "
            f"{same_document_duplicates} same-document non-person duplicate block(s)"
        )
    failures.extend(
        document_entity_execution_queue_failures(
            validation.get("document_entity_execution_queue")
        )
    )
    failures.extend(
        document_hard_identifier_claim_failures(
            validation.get("document_hard_identifier_claim_coverage")
        )
    )
    failures.extend(
        document_source_context_identifier_failures(
            validation.get("document_source_context_identifier_coverage")
        )
    )
    failures.extend(document_entity_integrity_failures(validation))
    for key, label in _RELATIONSHIP_FAILURES:
        count = int(validation.get(key) or 0)
        if count:
            failures.append(f"document projection has {count} {label}(s)")
    document_relationships = int(validation.get("document_relationships") or 0)
    document_contributions = int(
        validation.get("document_relationship_contributions") or 0
    )
    if document_contributions != document_relationships:
        failures.append(
            "document projection relationship contribution count "
            f"{document_contributions} != canonical relationship count {document_relationships}"
        )
    return failures
