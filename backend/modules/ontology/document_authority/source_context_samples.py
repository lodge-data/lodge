"""Sample payload helpers for document authority source-context diagnostics."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.document_context_identifiers.types import (
    DocumentContextClaimSpec,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    normalize_identifier_value,
)


def spec_health_sample(
    spec: DocumentContextClaimSpec,
    health: dict[str, Any],
) -> dict[str, Any]:
    source_fact_rows = int(health.get("source_fact_rows") or 0)
    rows_with_target_id = int(health.get("rows_with_target_id") or 0)
    rows_with_target_name = int(health.get("rows_with_target_name") or 0)
    candidate_rows = int(health.get("candidate_rows_with_id_and_name") or 0)
    return {
        "fact_mapping_id": str(spec.fact_mapping_id),
        "context_entity_type": spec.context_entity_type,
        "context_namespace_name": spec.context_namespace_name,
        "context_column": spec.context_column,
        "target_entity_type": spec.target_entity_type,
        "target_namespace_name": spec.target_namespace_name,
        "work_column": spec.context_column,
        "target_id_column": spec.target_id_column,
        "target_name_column": spec.target_name_column,
        "source_fact_rows": source_fact_rows,
        "rows_with_target_id": rows_with_target_id,
        "rows_with_target_name": rows_with_target_name,
        "candidate_rows_with_id_and_name": candidate_rows,
        "eligible": source_fact_rows > 0,
        "status": spec_health_status(
            source_fact_rows=source_fact_rows,
            rows_with_target_id=rows_with_target_id,
            rows_with_target_name=rows_with_target_name,
            candidate_rows_with_id_and_name=candidate_rows,
        ),
    }


def spec_health_status(
    *,
    source_fact_rows: int,
    rows_with_target_id: int,
    rows_with_target_name: int,
    candidate_rows_with_id_and_name: int,
) -> str:
    if source_fact_rows <= 0:
        return "no_source_fact_rows_for_work_context"
    if rows_with_target_id <= 0:
        return "source_rows_missing_target_id"
    if rows_with_target_name <= 0:
        return "source_rows_missing_target_name"
    if candidate_rows_with_id_and_name <= 0:
        return "source_rows_missing_complete_target_identity"
    return "source_rows_have_candidate_identity"


def candidate_sample(
    candidate: dict[str, Any],
    *,
    spec: DocumentContextClaimSpec,
    normalized_name: str,
) -> dict[str, Any]:
    sample = {
        "matched_name": candidate.get("matched_name"),
        "normalized_name": normalized_name,
        "namespace": spec.target_namespace_name,
        "raw_value": candidate.get("raw_value"),
        "work_id": candidate.get("work_id"),
        "fact_mapping_id": str(spec.fact_mapping_id),
        "fact_contribution_id": (
            str(candidate["fact_contribution_id"])
            if candidate.get("fact_contribution_id")
            else None
        ),
        "fact_row_key": candidate.get("fact_row_key"),
    }
    try:
        sample["normalized_value"] = normalize_identifier_value(
            spec.target_namespace_name,
            candidate["raw_value"],
        )
        sample["validation_status"] = "valid"
    except InvalidIdentityNamespaceError:
        sample["normalized_value"] = None
        sample["validation_status"] = "invalid"
    return sample
