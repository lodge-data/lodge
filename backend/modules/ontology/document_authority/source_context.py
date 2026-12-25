"""Bounded source-context status for document authority enrichment groups."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.document_authority.source_context_samples import (
    candidate_sample,
    spec_health_sample,
)
from backend.modules.ontology.document_context_identifiers.claims import (
    _document_context_claim_specs,
)
from backend.modules.ontology.document_context_identifiers.queries import (
    fact_candidate_health_for_work_ids,
    fact_candidates_for_work_ids,
    name_key,
)
from backend.modules.ontology.document_context_identifiers.types import (
    DocumentContextClaimSpec,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    normalize_identifier_value,
)

SPEC_HEALTH_SAMPLE_LIMIT = 5


def attach_document_authority_source_context_status(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    groups: list[dict[str, Any]],
) -> None:
    if not groups:
        return
    specs = [
        spec
        for spec in _document_context_claim_specs(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        )
        if spec.target_entity_type == entity_type_name
    ]
    other_source_context_by_work_id = _other_source_context_summaries(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        specs=specs,
        work_ids=sorted(
            {
                str(work_id)
                for group in groups
                for work_id in group.get("work_context_ids") or []
                if work_id
            }
        ),
    )
    for group in groups:
        group["source_context_status"] = _source_context_status_for_group(
            session,
            tenant_id=tenant_id,
            specs=specs,
            group=group,
            other_source_context_by_work_id=other_source_context_by_work_id,
        )


def _source_context_status_for_group(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    specs: list[DocumentContextClaimSpec],
    group: dict[str, Any],
    other_source_context_by_work_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    if not specs:
        return _source_context_status(
            "no_source_context_spec",
            specs=0,
            eligible_specs=0,
            ineligible_specs=0,
            work_ids=list(group.get("work_context_ids") or []),
        )
    work_ids = [str(item) for item in group.get("work_context_ids") or [] if item]
    if not work_ids:
        return _source_context_status(
            "no_document_work_context",
            specs=len(specs),
            eligible_specs=0,
            ineligible_specs=len(specs),
            work_ids=[],
        )

    normalized_name = str(group.get("normalized_name") or "")
    totals = {
        "source_fact_rows": 0,
        "rows_with_target_id": 0,
        "rows_with_target_name": 0,
        "candidate_rows_with_id_and_name": 0,
    }
    candidate_samples: list[dict[str, Any]] = []
    unique_values: set[tuple[str, str]] = set()
    invalid_identifier_matches = 0
    source_name_mismatch = False
    eligible_specs = 0
    spec_health_samples: list[dict[str, Any]] = []
    for spec in specs:
        spec_work_ids = _work_ids_for_spec(group, spec)
        if not spec_work_ids:
            continue
        health = fact_candidate_health_for_work_ids(
            session,
            tenant_id=tenant_id,
            spec=spec,
            work_ids=spec_work_ids,
        )
        if len(spec_health_samples) < SPEC_HEALTH_SAMPLE_LIMIT:
            spec_health_samples.append(spec_health_sample(spec, health))
        for key in totals:
            totals[key] += int(health.get(key) or 0)
        if int(health.get("source_fact_rows") or 0) <= 0:
            continue
        eligible_specs += 1
        candidates = fact_candidates_for_work_ids(
            session,
            tenant_id=tenant_id,
            spec=spec,
            work_ids=spec_work_ids,
        )
        for candidate in candidates:
            candidate_name = name_key(candidate.get("matched_name"))
            if len(candidate_samples) < 5:
                candidate_samples.append(
                    candidate_sample(
                        candidate,
                        spec=spec,
                        normalized_name=candidate_name,
                    )
                )
            if candidate_name != normalized_name:
                source_name_mismatch = True
                continue
            try:
                normalized_value = normalize_identifier_value(
                    spec.target_namespace_name,
                    candidate["raw_value"],
                )
            except InvalidIdentityNamespaceError:
                invalid_identifier_matches += 1
                continue
            unique_values.add((spec.target_namespace_name, normalized_value))

    code = _source_context_code(
        source_fact_rows=totals["source_fact_rows"],
        candidate_rows_with_id_and_name=totals["candidate_rows_with_id_and_name"],
        matching_source_values=len(unique_values),
        invalid_identifier_matches=invalid_identifier_matches,
        source_name_mismatch=source_name_mismatch,
    )
    other_source_context = (
        _combine_other_source_context(
            work_ids=work_ids,
            other_source_context_by_work_id=other_source_context_by_work_id,
        )
        if code == "no_source_fact_rows"
        else {}
    )
    return _source_context_status(
        code,
        specs=len(specs),
        eligible_specs=eligible_specs,
        ineligible_specs=max(len(specs) - eligible_specs, 0),
        work_ids=work_ids,
        source_fact_rows=totals["source_fact_rows"],
        rows_with_target_id=totals["rows_with_target_id"],
        rows_with_target_name=totals["rows_with_target_name"],
        candidate_rows_with_id_and_name=totals["candidate_rows_with_id_and_name"],
        matching_source_values=len(unique_values),
        invalid_identifier_matches=invalid_identifier_matches,
        candidate_samples=candidate_samples,
        spec_health_samples=spec_health_samples,
        other_source_context=other_source_context,
    )


def _work_ids_for_spec(
    group: dict[str, Any],
    spec: DocumentContextClaimSpec,
) -> list[str]:
    by_namespace = group.get("source_context_ids_by_namespace")
    if isinstance(by_namespace, dict):
        ids = by_namespace.get(spec.context_namespace_name)
        if isinstance(ids, list):
            return [str(item) for item in ids if item]
    return [str(item) for item in group.get("work_context_ids") or [] if item]


def _source_context_code(
    *,
    source_fact_rows: int,
    candidate_rows_with_id_and_name: int,
    matching_source_values: int,
    invalid_identifier_matches: int,
    source_name_mismatch: bool,
) -> str:
    if source_fact_rows <= 0:
        return "no_source_fact_rows"
    if candidate_rows_with_id_and_name <= 0:
        return "source_fact_rows_missing_target_identity"
    if matching_source_values == 1:
        return "unique_source_context_match"
    if matching_source_values > 1:
        return "ambiguous_source_context_match"
    if invalid_identifier_matches > 0:
        return "invalid_source_context_identifier"
    if source_name_mismatch:
        return "source_name_mismatch"
    return "source_context_unresolved"


def _source_context_status(
    code: str,
    *,
    specs: int,
    eligible_specs: int,
    ineligible_specs: int,
    work_ids: list[str],
    source_fact_rows: int = 0,
    rows_with_target_id: int = 0,
    rows_with_target_name: int = 0,
    candidate_rows_with_id_and_name: int = 0,
    matching_source_values: int = 0,
    invalid_identifier_matches: int = 0,
    candidate_samples: list[dict[str, Any]] | None = None,
    spec_health_samples: list[dict[str, Any]] | None = None,
    other_source_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "specs": specs,
        "eligible_specs": eligible_specs,
        "ineligible_specs": ineligible_specs,
        "work_context_ids": work_ids,
        "source_fact_rows": source_fact_rows,
        "rows_with_target_id": rows_with_target_id,
        "rows_with_target_name": rows_with_target_name,
        "candidate_rows_with_id_and_name": candidate_rows_with_id_and_name,
        "matching_source_values": matching_source_values,
        "invalid_identifier_matches": invalid_identifier_matches,
        "candidate_samples": candidate_samples or [],
        "spec_health_samples": spec_health_samples or [],
        "other_source_context": other_source_context
        or {
            "rows": 0,
            "rows_by_mapping_status": {},
            "rows_by_entity_type": {},
            "active_non_spec_mapping_ids": [],
            "inactive_mapping_ids_with_active_replacement": [],
            "inactive_mapping_ids_without_active_replacement": [],
            "mappings": [],
        },
    }


def _other_source_context_summaries(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    specs: list[DocumentContextClaimSpec],
    work_ids: list[str],
) -> dict[str, dict[str, Any]]:
    spec_mapping_ids = {spec.fact_mapping_id for spec in specs}
    work_columns = sorted({spec.context_column for spec in specs if spec.context_column})
    if not spec_mapping_ids or not work_columns or not work_ids:
        return {}
    by_work_id: dict[str, dict[str, Any]] = {}
    for work_column in work_columns:
        for row in session.execute(
            text(
                """
                SELECT
                    COALESCE(
                        contribution.identity_values ->> :work_column,
                        contribution.source_columns ->> :work_column
                    ) AS work_id,
                    contribution.mapping_id,
                    mapping.name AS mapping_name,
                    mapping.status AS mapping_status,
                    mapping.mapping_config ->> 'entity_type' AS entity_type,
                    mapping.datatable_id,
                    array_remove(
                        array_agg(DISTINCT active_mapping.id::text),
                        NULL
                    ) AS active_replacement_mapping_ids,
                    count(DISTINCT contribution.id)::bigint AS row_count
                FROM entity_tabular_contributions contribution
                LEFT JOIN tabular_ontology_mappings mapping
                  ON mapping.id = contribution.mapping_id
                 AND mapping.project_id = contribution.project_id
                LEFT JOIN tabular_ontology_mappings active_mapping
                  ON active_mapping.project_id = contribution.project_id
                 AND active_mapping.datatable_id = mapping.datatable_id
                 AND active_mapping.status = 'active'
                 AND active_mapping.id != mapping.id
                 AND active_mapping.mapping_config ->> 'entity_type'
                     = mapping.mapping_config ->> 'entity_type'
                WHERE contribution.project_id = :project_id
                  AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                       OR contribution.tenant_id = :tenant_id)
                  AND contribution.mapping_id <> ALL(:spec_mapping_ids)
                  AND NULLIF(
                      COALESCE(
                          contribution.identity_values ->> :work_column,
                          contribution.source_columns ->> :work_column
                      ),
                      ''
                  ) = ANY(:work_ids)
                GROUP BY
                    work_id,
                    contribution.mapping_id,
                    mapping.name,
                    mapping.status,
                    mapping.mapping_config ->> 'entity_type',
                    mapping.datatable_id
                ORDER BY row_count DESC, work_id, mapping.name NULLS LAST
                """
            ),
            {
                "project_id": project_id,
                "tenant_id": tenant_id,
                "spec_mapping_ids": list(spec_mapping_ids),
                "work_column": work_column,
                "work_ids": work_ids,
            },
        ).mappings():
            work_id = str(row["work_id"])
            rows_by_mapping = by_work_id.setdefault(work_id, {})
            key = str(row["mapping_id"])
            item = rows_by_mapping.setdefault(
                key,
                {
                    "mapping_id": key,
                    "mapping_name": row.get("mapping_name"),
                    "mapping_status": row.get("mapping_status"),
                    "entity_type": row.get("entity_type"),
                    "datatable_id": (
                        str(row["datatable_id"]) if row.get("datatable_id") else None
                    ),
                    "active_replacement_mapping_ids": sorted(
                        str(item)
                        for item in (row.get("active_replacement_mapping_ids") or [])
                    ),
                    "rows": 0,
                    "work_columns": [],
                },
            )
            item["rows"] += int(row["row_count"] or 0)
            if work_column not in item["work_columns"]:
                item["work_columns"].append(work_column)
    return {
        work_id: _other_source_context_payload(rows_by_mapping)
        for work_id, rows_by_mapping in by_work_id.items()
    }


def _combine_other_source_context(
    *,
    work_ids: list[str],
    other_source_context_by_work_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    rows_by_mapping: dict[str, dict[str, Any]] = {}
    for work_id in work_ids:
        for item in (
            other_source_context_by_work_id.get(work_id, {}).get("mappings") or []
        ):
            mapping_id = str(item["mapping_id"])
            target = rows_by_mapping.setdefault(mapping_id, {**item, "rows": 0})
            target["rows"] += int(item.get("rows") or 0)
            target["work_columns"] = sorted(
                {
                    *[str(column) for column in target.get("work_columns") or []],
                    *[str(column) for column in item.get("work_columns") or []],
                }
            )
    return _other_source_context_payload(rows_by_mapping)


def _other_source_context_payload(
    rows_by_mapping: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    mappings = sorted(
        rows_by_mapping.values(),
        key=lambda item: (-int(item["rows"]), str(item.get("mapping_name") or "")),
    )
    rows_by_mapping_status: dict[str, int] = {}
    rows_by_entity_type: dict[str, int] = {}
    active_non_spec_mapping_ids: set[str] = set()
    inactive_with_replacement_ids: set[str] = set()
    inactive_without_replacement_ids: set[str] = set()
    for item in mappings:
        row_count = int(item["rows"])
        mapping_status = str(item.get("mapping_status") or "unknown")
        entity_type = str(item.get("entity_type") or "unknown")
        mapping_id = str(item.get("mapping_id") or "")
        replacement_ids = item.get("active_replacement_mapping_ids") or []
        rows_by_mapping_status[mapping_status] = (
            rows_by_mapping_status.get(mapping_status, 0) + row_count
        )
        rows_by_entity_type[entity_type] = (
            rows_by_entity_type.get(entity_type, 0) + row_count
        )
        if mapping_status == "active":
            active_non_spec_mapping_ids.add(mapping_id)
        elif replacement_ids:
            inactive_with_replacement_ids.add(mapping_id)
        else:
            inactive_without_replacement_ids.add(mapping_id)
    return {
        "rows": sum(int(item["rows"]) for item in mappings),
        "rows_by_mapping_status": dict(sorted(rows_by_mapping_status.items())),
        "rows_by_entity_type": dict(sorted(rows_by_entity_type.items())),
        "active_non_spec_mapping_ids": sorted(active_non_spec_mapping_ids),
        "inactive_mapping_ids_with_active_replacement": sorted(inactive_with_replacement_ids),
        "inactive_mapping_ids_without_active_replacement": sorted(inactive_without_replacement_ids),
        "mappings": mappings[:5],
    }
