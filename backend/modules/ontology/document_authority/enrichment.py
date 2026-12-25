"""Bounded authority-enrichment diagnostics for document-derived entities."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets import AssetKind
from backend.modules.ontology.document_authority.actions import (
    document_authority_action_summary,
)
from backend.modules.ontology.document_authority.context_ids import (
    source_context_ids_by_namespace,
    source_context_namespace_label,
)
from backend.modules.ontology.document_authority.local_candidates import (
    attach_local_authority_candidates,
)
from backend.modules.ontology.document_authority.readiness import (
    document_authority_readiness_for_project,
    local_authority_readiness_for_groups,
)
from backend.modules.ontology.document_authority.source_context import (
    attach_document_authority_source_context_status,
)
from backend.modules.ontology.document_authority.source_context_summary import (
    document_authority_source_context_summary,
)
from backend.modules.ontology.document_context_identifiers.claims import (
    _document_context_claim_specs,
)
from backend.modules.ontology.document_context_identifiers.queries import (
    name_key,
)
from backend.modules.ontology.document_context_identifiers.types import (
    DocumentContextClaimSpec,
)
from backend.modules.ontology.identity_resolution.types import _normalize_key

_DEFAULT_MAX_SOURCE_ROWS = 5000


def document_authority_enrichment_needs_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    max_groups: int = 25,
    max_contexts_per_group: int = 5,
    max_authority_candidates_per_group: int = 5,
    max_source_rows: int = _DEFAULT_MAX_SOURCE_ROWS,
) -> dict[str, Any]:
    """Return source-agnostic authority lookup batches for document ID gaps.

    This is an audit/control-plane queue, not a resolver. It groups document
    entities that lack contract-defined hard identifiers into bounded lookup
    batches keyed by target entity type, requested namespace, normalized name,
    and available document work context.
    """

    normalized_entity_type = _normalize_key(entity_type_name)
    normalized_namespaces = sorted(
        {
            _normalize_key(namespace)
            for namespace in namespaces
            if isinstance(namespace, str) and namespace.strip()
        }
    )
    if not normalized_entity_type or not normalized_namespaces:
        return _empty_payload(normalized_entity_type, normalized_namespaces)

    total_missing = _missing_document_entity_count(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
        namespaces=normalized_namespaces,
    )
    source_rows = _missing_document_entity_rows(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
        namespaces=normalized_namespaces,
        limit=max(0, max_source_rows),
    )
    context_specs = [
        spec
        for spec in _document_context_claim_specs(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        )
        if spec.target_entity_type == normalized_entity_type
    ]
    groups = _group_enrichment_rows(
        source_rows,
        entity_type_name=normalized_entity_type,
        namespaces=normalized_namespaces,
        context_specs=context_specs,
        max_groups=max(0, max_groups),
        max_contexts_per_group=max(0, max_contexts_per_group),
    )
    attach_local_authority_candidates(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
        namespaces=normalized_namespaces,
        groups=groups,
        max_candidates_per_group=max(0, max_authority_candidates_per_group),
    )
    attach_document_authority_source_context_status(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
        groups=groups,
    )
    sampled_entities = sum(int(group["sample_entity_count"]) for group in groups)
    sampled_local_authority_readiness = local_authority_readiness_for_groups(
        groups,
        entity_type_name=normalized_entity_type,
    )
    local_authority_readiness = document_authority_readiness_for_project(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
        namespaces=normalized_namespaces,
    )
    source_context_summary = document_authority_source_context_summary(groups)
    return {
        "target_entity_type": normalized_entity_type,
        "requested_namespaces": normalized_namespaces,
        "total_missing_document_entities": total_missing,
        "sampled_document_entities": len(source_rows),
        "source_rows_truncated": total_missing > len(source_rows),
        "group_count": len(groups),
        "sampled_entities_in_groups": sampled_entities,
        "groups_truncated": (
            total_missing > len(source_rows)
            or len(groups) < _unbounded_group_count(source_rows)
        ),
        "local_authority_readiness": local_authority_readiness,
        "sampled_local_authority_readiness": sampled_local_authority_readiness,
        "source_context_summary": source_context_summary,
        "action_summary": document_authority_action_summary(
            readiness=local_authority_readiness,
            total_missing_document_entities=total_missing,
            source_context_summary=source_context_summary,
        ),
        "groups": groups,
    }


def _empty_payload(
    entity_type_name: str,
    namespaces: list[str],
) -> dict[str, Any]:
    readiness = local_authority_readiness_for_groups(
        [],
        entity_type_name=entity_type_name,
    )
    source_context_summary = document_authority_source_context_summary([])
    return {
        "target_entity_type": entity_type_name,
        "requested_namespaces": namespaces,
        "total_missing_document_entities": 0,
        "sampled_document_entities": 0,
        "source_rows_truncated": False,
        "group_count": 0,
        "sampled_entities_in_groups": 0,
        "groups_truncated": False,
        "local_authority_readiness": readiness,
        "sampled_local_authority_readiness": readiness,
        "source_context_summary": source_context_summary,
        "action_summary": document_authority_action_summary(
            readiness=readiness,
            total_missing_document_entities=0,
            source_context_summary=source_context_summary,
        ),
        "groups": [],
    }


def _missing_document_entity_count(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
) -> int:
    row = session.execute(
        text(
            """
            SELECT count(*)::bigint AS entity_count
            FROM entities e
            JOIN documents d ON d.id = e.source_asset_id
                AND d.project_id = e.project_id
                AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
            WHERE e.project_id = :project_id
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
              AND e.entity_type = :entity_type
              AND e.source_asset_kind = :document_kind
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_identifier_claims claim
                  WHERE claim.project_id = e.project_id
                    AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                         OR claim.tenant_id = :tenant_id)
                    AND claim.entity_id = e.id
                    AND claim.revoked_at IS NULL
                    AND claim.namespace_name = ANY(:namespaces)
              )
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": entity_type_name,
            "document_kind": AssetKind.DOCUMENT.value,
            "namespaces": namespaces,
        },
    ).one()
    return int(row.entity_count or 0)


def _missing_document_entity_rows(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    limit: int,
) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    rows = session.execute(
        text(
            """
            SELECT
                e.id AS entity_id,
                e.canonical_name,
                d.id AS document_id,
                d.title AS document_title,
                d.source_path AS document_source_path
            FROM entities e
            JOIN documents d ON d.id = e.source_asset_id
                AND d.project_id = e.project_id
                AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
            WHERE e.project_id = :project_id
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
              AND e.entity_type = :entity_type
              AND e.source_asset_kind = :document_kind
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_identifier_claims claim
                  WHERE claim.project_id = e.project_id
                    AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                         OR claim.tenant_id = :tenant_id)
                    AND claim.entity_id = e.id
                    AND claim.revoked_at IS NULL
                    AND claim.namespace_name = ANY(:namespaces)
              )
            ORDER BY lower(e.canonical_name), e.id
            LIMIT :limit
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": entity_type_name,
            "document_kind": AssetKind.DOCUMENT.value,
            "namespaces": namespaces,
            "limit": limit,
        },
    ).mappings()
    return [dict(row) for row in rows]


def _group_enrichment_rows(
    rows: list[dict[str, Any]],
    *,
    entity_type_name: str,
    namespaces: list[str],
    context_specs: list[DocumentContextClaimSpec],
    max_groups: int,
    max_contexts_per_group: int,
) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        context_ids_by_namespace = source_context_ids_by_namespace(
            str(row.get("document_source_path") or ""),
            context_specs=context_specs,
        )
        work_ids = sorted(
            {
                context_id
                for context_ids in context_ids_by_namespace.values()
                for context_id in context_ids
            }
        )
        key = name_key(row.get("canonical_name"))
        group = grouped.setdefault(
            key,
            {
                "target_entity_type": entity_type_name,
                "requested_namespaces": namespaces,
                "canonical_name": row.get("canonical_name") or "",
                "normalized_name": key,
                "work_context_namespace": source_context_namespace_label(context_specs),
                "source_context_namespaces": sorted(
                    {spec.context_namespace_name for spec in context_specs}
                ),
                "source_context_ids_by_namespace": {},
                "work_context_ids": [],
                "sample_entity_count": 0,
                "sample_contexts": [],
            },
        )
        group["sample_entity_count"] += 1
        group["work_context_ids"] = sorted({*group["work_context_ids"], *work_ids})
        for namespace_name, context_ids in context_ids_by_namespace.items():
            current_ids = group["source_context_ids_by_namespace"].get(namespace_name, [])
            group["source_context_ids_by_namespace"][namespace_name] = sorted(
                {*current_ids, *context_ids}
            )
        if len(group["sample_contexts"]) < max_contexts_per_group:
            group["sample_contexts"].append(
                {
                    "entity_id": str(row["entity_id"]),
                    "document_id": str(row["document_id"]),
                    "document_title": row.get("document_title"),
                    "document_source_path": row.get("document_source_path"),
                    "source_context_ids_by_namespace": context_ids_by_namespace,
                    "work_context_ids": work_ids,
                }
            )

    sorted_groups = sorted(
        grouped.values(),
        key=lambda item: (-int(item["sample_entity_count"]), item["normalized_name"]),
    )
    return sorted_groups[:max_groups]


def _unbounded_group_count(rows: list[dict[str, Any]]) -> int:
    return len({name_key(row.get("canonical_name")) for row in rows})
