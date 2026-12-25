"""Diagnostics for document-context identifier claim backfills."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.document_context_identifiers.claims import (
    _document_context_claim_specs,
)
from backend.modules.ontology.document_context_identifiers.queries import (
    document_entities_with_work_context,
    fact_candidate_health_for_work_ids,
    fact_candidates_for_work_ids,
    name_key,
)
from backend.modules.ontology.document_context_identifiers.types import (
    DocumentContextClaimSpec,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    _normalize_key,
    normalize_identifier_value,
)


def document_context_identifier_claim_diagnostics_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
    max_work_ids: int = 5000,
    max_specs: int = 200,
) -> dict[str, Any]:
    """Explain why document-context hard identifier claims can or cannot be emitted."""

    selected = _normalize_key(entity_type_name) if entity_type_name else None
    specs = [
        spec
        for spec in _document_context_claim_specs(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        )
        if selected is None or spec.target_entity_type == selected
    ]
    bounded_specs = specs[: max(0, max_specs)]
    by_spec: list[dict[str, Any]] = []
    for spec in bounded_specs:
        by_spec.append(
            _document_context_claim_diagnostics_for_spec(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                spec=spec,
                max_work_ids=max_work_ids,
            )
        )
    by_entity_type = _roll_up_diagnostics_by_entity_type(by_spec)
    return {
        "specs": len(specs),
        "specs_evaluated": len(bounded_specs),
        "specs_truncated": len(specs) > len(bounded_specs),
        "by_entity_type": sorted(
            by_entity_type.values(),
            key=lambda row: row["target_entity_type"],
        ),
        "by_spec": [_public_diagnostic_row(item) for item in by_spec],
    }


def _public_diagnostic_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def _roll_up_diagnostics_by_entity_type(
    by_spec: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    by_entity_type: dict[str, dict[str, Any]] = {}
    for item in by_spec:
        entity_type = str(item["target_entity_type"])
        target = by_entity_type.setdefault(
            entity_type,
            {
                "target_entity_type": entity_type,
                "specs": 0,
                "document_entities_with_work_context": 0,
                "distinct_work_ids": 0,
                "work_ids_evaluated": 0,
                "source_fact_rows": 0,
                "eligible_specs": 0,
                "ineligible_specs": 0,
                "rows_with_target_id": 0,
                "rows_with_target_name": 0,
                "candidate_rows_with_id_and_name": 0,
                "unique_context_matches": 0,
                "ambiguous_context_matches": 0,
                "missing_context_matches": 0,
                "missing_contexts_with_work_candidates": 0,
                "missing_contexts_without_work_candidates": 0,
                "invalid_identifier_value_matches": 0,
                "work_ids_truncated": False,
                "_missing_context_entity_ids": set(),
                "_missing_context_entity_ids_with_work_candidates": set(),
            },
        )
        target["specs"] += 1
        if item.get("eligible_for_backfill"):
            target["eligible_specs"] += 1
        else:
            target["ineligible_specs"] += 1
        for key in (
            "document_entities_with_work_context",
            "distinct_work_ids",
            "work_ids_evaluated",
            "unique_context_matches",
            "ambiguous_context_matches",
            "missing_context_matches",
            "invalid_identifier_value_matches",
        ):
            target[key] = max(int(target.get(key) or 0), int(item.get(key) or 0))
        target["_missing_context_entity_ids"].update(
            item.get("_missing_context_entity_ids") or set()
        )
        target["_missing_context_entity_ids_with_work_candidates"].update(
            item.get("_missing_context_entity_ids_with_work_candidates") or set()
        )
        for key in (
            "source_fact_rows",
            "rows_with_target_id",
            "rows_with_target_name",
            "candidate_rows_with_id_and_name",
        ):
            target[key] += int(item.get(key) or 0)
        target["work_ids_truncated"] = bool(
            target["work_ids_truncated"] or item.get("work_ids_truncated")
        )
    for target in by_entity_type.values():
        missing_ids = target.pop("_missing_context_entity_ids")
        with_candidate_ids = target.pop(
            "_missing_context_entity_ids_with_work_candidates"
        )
        target["missing_context_matches"] = len(missing_ids)
        target["missing_contexts_with_work_candidates"] = len(with_candidate_ids)
        target["missing_contexts_without_work_candidates"] = len(
            missing_ids - with_candidate_ids
        )
    return by_entity_type


def _document_context_claim_diagnostics_for_spec(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    spec: DocumentContextClaimSpec,
    max_work_ids: int,
) -> dict[str, Any]:
    doc_entities = document_entities_with_work_context(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        context_entity_type_name=spec.context_entity_type,
        context_namespace_name=spec.context_namespace_name,
        entity_type_name=spec.target_entity_type,
        namespace_name=spec.target_namespace_name,
    )
    work_ids = sorted({item["work_id"] for item in doc_entities})
    bounded_work_ids = work_ids[: max(0, max_work_ids)]
    health = fact_candidate_health_for_work_ids(
        session,
        tenant_id=tenant_id,
        spec=spec,
        work_ids=bounded_work_ids,
    )
    eligible = int(health.get("source_fact_rows") or 0) > 0
    candidates = (
        fact_candidates_for_work_ids(
            session,
            tenant_id=tenant_id,
            spec=spec,
            work_ids=bounded_work_ids,
        )
        if eligible
        else []
    )
    candidates_by_context: dict[tuple[str, str], list[dict[str, Any]]] = {}
    candidates_by_work: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        key = (candidate["work_id"], name_key(candidate["matched_name"]))
        candidates_by_context.setdefault(key, []).append(candidate)
        candidates_by_work.setdefault(candidate["work_id"], []).append(candidate)

    match_counts = _context_match_counts(
        doc_entities=doc_entities,
        bounded_work_ids=set(bounded_work_ids),
        candidates_by_context=candidates_by_context,
        candidates_by_work=candidates_by_work,
        namespace_name=spec.target_namespace_name,
    )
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
        "document_entities_with_work_context": len(doc_entities),
        "distinct_work_ids": len(work_ids),
        "work_ids_evaluated": len(bounded_work_ids),
        "work_ids_truncated": len(work_ids) > len(bounded_work_ids),
        "eligible_for_backfill": eligible,
        "ineligible_reason": (
            None if eligible else "no_source_rows_for_document_work_context"
        ),
        **health,
        **match_counts,
    }


def _context_match_counts(
    *,
    doc_entities: list[dict[str, Any]],
    bounded_work_ids: set[str],
    candidates_by_context: dict[tuple[str, str], list[dict[str, Any]]],
    candidates_by_work: dict[str, list[dict[str, Any]]],
    namespace_name: str,
) -> dict[str, Any]:
    unique_matches = 0
    ambiguous_matches = 0
    missing_matches = 0
    missing_with_work_candidates = 0
    missing_without_work_candidates = 0
    invalid_identifier_matches = 0
    missing_context_entity_ids: set[str] = set()
    missing_context_entity_ids_with_work_candidates: set[str] = set()
    candidate_name_mismatch_samples: list[dict[str, Any]] = []
    for entity in doc_entities:
        if entity["work_id"] not in bounded_work_ids:
            continue
        entity_id = str(entity["entity_id"])
        work_candidates = candidates_by_work.get(entity["work_id"], [])
        context_candidates = candidates_by_context.get(
            (entity["work_id"], name_key(entity["canonical_name"])),
            [],
        )
        if not context_candidates:
            missing_matches += 1
            missing_context_entity_ids.add(entity_id)
            if work_candidates:
                missing_with_work_candidates += 1
                missing_context_entity_ids_with_work_candidates.add(entity_id)
            else:
                missing_without_work_candidates += 1
            if len(candidate_name_mismatch_samples) < 5:
                sample_candidates = _candidate_name_samples(
                    work_candidates,
                    namespace_name=namespace_name,
                )
                if sample_candidates:
                    candidate_name_mismatch_samples.append(
                        {
                            "entity_id": str(entity["entity_id"]),
                            "canonical_name": entity["canonical_name"],
                            "normalized_name": name_key(entity["canonical_name"]),
                            "work_id": entity["work_id"],
                            "document_id": str(entity["document_id"]),
                            "document_title": entity.get("document_title"),
                            "candidate_count_for_work": len(
                                candidates_by_work.get(entity["work_id"], [])
                            ),
                            "candidate_samples": sample_candidates,
                        }
                    )
            continue
        unique_values: set[str] = set()
        invalid_values = 0
        for candidate in context_candidates:
            try:
                unique_values.add(
                    normalize_identifier_value(namespace_name, candidate["raw_value"])
                )
            except InvalidIdentityNamespaceError:
                invalid_values += 1
        if invalid_values:
            invalid_identifier_matches += 1
        if len(unique_values) == 1:
            unique_matches += 1
        elif len(unique_values) > 1:
            ambiguous_matches += 1
        else:
            missing_matches += 1
            missing_context_entity_ids.add(entity_id)
            missing_context_entity_ids_with_work_candidates.add(entity_id)
    return {
        "unique_context_matches": unique_matches,
        "ambiguous_context_matches": ambiguous_matches,
        "missing_context_matches": missing_matches,
        "missing_contexts_with_work_candidates": missing_with_work_candidates,
        "missing_contexts_without_work_candidates": missing_without_work_candidates,
        "invalid_identifier_value_matches": invalid_identifier_matches,
        "_missing_context_entity_ids": missing_context_entity_ids,
        "_missing_context_entity_ids_with_work_candidates": (
            missing_context_entity_ids_with_work_candidates
        ),
        "candidate_name_mismatch_samples": candidate_name_mismatch_samples,
    }


def _candidate_name_samples(
    candidates: list[dict[str, Any]],
    *,
    namespace_name: str,
) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for candidate in sorted(
        candidates,
        key=lambda item: (name_key(item.get("matched_name")), str(item.get("raw_value") or "")),
    ):
        try:
            normalized_value = normalize_identifier_value(namespace_name, candidate["raw_value"])
        except InvalidIdentityNamespaceError:
            continue
        key = (name_key(candidate.get("matched_name")), normalized_value)
        if key in seen:
            continue
        seen.add(key)
        samples.append(
            {
                "matched_name": candidate["matched_name"],
                "normalized_name": key[0],
                "namespace": namespace_name,
                "raw_value": candidate.get("raw_value"),
                "normalized_value": normalized_value,
                "validation_status": "valid",
                "work_id": candidate.get("work_id"),
                "fact_contribution_id": (
                    str(candidate["fact_contribution_id"])
                    if candidate.get("fact_contribution_id")
                    else None
                ),
                "fact_row_key": candidate.get("fact_row_key"),
            }
        )
        if len(samples) >= 5:
            break
    return samples


__all__ = ["document_context_identifier_claim_diagnostics_for_project"]
