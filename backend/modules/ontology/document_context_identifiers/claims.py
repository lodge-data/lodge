"""Contextual identifier claims for document entities backed by source fact rows."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.provenance.properties import datatable_cell_source_locator
from backend.models.access.users import User  # noqa: F401
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.knowledge.entities import Entity  # noqa: F401
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.ontology_entity_contributions import (
    OntologyEntityContribution,  # noqa: F401
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.projects.projects import Project  # noqa: F401
from backend.models.tables.tabular_ontology import (  # noqa: F401
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.document_context_identifiers.queries import (
    document_entities_with_work_context,
    fact_candidate_health_for_work_ids,
    fact_candidates_for_work_ids,
    name_key,
)
from backend.modules.ontology.document_context_identifiers.types import DocumentContextClaimSpec
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.modules.ontology.identity_resolution.types import (
    IDENTITY_NAMESPACE_CHANGED_EVENT,
    InvalidIdentityNamespaceError,
    _normalize_key,
    normalize_identifier_value,
)
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.lineage import mappings_by_reference


def backfill_document_context_identifier_claims_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
) -> int:
    """Backfill hard claims when document entities match source fact context exactly."""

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
    if not specs:
        return 0

    namespaces = {row.name: row for row in seed_identity_namespaces(session, tenant_id=tenant_id)}
    existing = _existing_claim_keys(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=selected,
    )
    inserted = 0
    for spec in specs:
        for match in _unique_context_matches(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            spec=spec,
        ):
            key = (
                match["entity_id"],
                spec.target_namespace_name,
                match["normalized_value"],
            )
            if key in existing:
                continue
            session.add(
                EntityIdentifierClaim(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    entity_id=match["entity_id"],
                    entity_type_name=spec.target_entity_type,
                    namespace_id=namespaces[spec.target_namespace_name].id,
                    namespace_name=spec.target_namespace_name,
                    raw_value=match["raw_value"],
                    normalized_value=match["normalized_value"],
                    source_asset_kind=AssetKind.DOCUMENT.value,
                    source_asset_id=match["document_id"],
                    source_locator={
                        "document_source_path": match["document_source_path"],
                        "source_fact": datatable_cell_source_locator(
                            row_key=match["fact_row_key"],
                            identity=match["fact_identity_values"],
                            columns=[
                                spec.context_column,
                                spec.target_id_column,
                                spec.target_name_column,
                            ],
                            source_transaction_id=match["source_transaction_id"],
                        ),
                    },
                    source_materialization_id=match["source_materialization_id"],
                    projection_run_id=match["projection_run_id"],
                    confidence=1.0,
                    validation_status="valid",
                    metadata_json={
                        "source": "document_context.source_fact_identity",
                        "fact_mapping_id": str(spec.fact_mapping_id),
                        "fact_contribution_id": str(match["fact_contribution_id"]),
                        "context_entity_type": spec.context_entity_type,
                        "context_namespace_name": spec.context_namespace_name,
                        "context_column": spec.context_column,
                        "target_id_column": spec.target_id_column,
                        "target_name_column": spec.target_name_column,
                    },
                )
            )
            existing.add(key)
            inserted += 1
    if inserted:
        session.flush()
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=tenant_id,
                verb=IDENTITY_NAMESPACE_CHANGED_EVENT,
                project_id=project_id,
                payload={
                    "claims_inserted": inserted,
                    "source": "document_context.source_fact_identity",
                },
            ),
        )
    return inserted


ClaimKey = tuple[uuid.UUID | None, str, str]


def _existing_claim_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> set[ClaimKey]:
    stmt = select(EntityIdentifierClaim).where(
        col(EntityIdentifierClaim.project_id) == project_id,
        col(EntityIdentifierClaim.revoked_at).is_(None),
    )
    if entity_type_name is not None:
        stmt = stmt.where(col(EntityIdentifierClaim.entity_type_name) == entity_type_name)
    if tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == tenant_id)
    return {
        (claim.entity_id, claim.namespace_name, claim.normalized_value)
        for claim in session.exec(stmt)
    }


def _document_context_claim_specs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> list[DocumentContextClaimSpec]:
    mappings = _active_mappings(session, tenant_id=tenant_id, project_id=project_id)
    # References may store an earlier version id; key those to the current one too.
    mappings_by_id = mappings_by_reference(
        session, mappings, project_id=project_id, tenant_id=tenant_id
    )
    specs: list[DocumentContextClaimSpec] = []
    for fact_mapping in mappings:
        config = dict(fact_mapping.mapping_config or {})
        relationships = [
            relationship
            for relationship in config.get("relationship_mappings") or []
            if isinstance(relationship, dict)
        ]
        context_specs = _context_relationship_specs(relationships, mappings_by_id)
        for context_spec in context_specs:
            for relationship in relationships:
                spec = _claim_spec_for_relationship(
                    relationship,
                    fact_mapping=fact_mapping,
                    fact_config=config,
                    mappings_by_id=mappings_by_id,
                    context_spec=context_spec,
                )
                if spec is not None:
                    specs.append(spec)
    return specs


def _active_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> list[TabularOntologyMapping]:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
    return list(session.exec(stmt).all())


ContextRelationshipSpec = tuple[str, str, str]


def _context_relationship_specs(
    relationships: list[dict[str, Any]],
    mappings_by_id: dict[uuid.UUID, TabularOntologyMapping],
) -> list[ContextRelationshipSpec]:
    specs: list[ContextRelationshipSpec] = []
    seen: set[ContextRelationshipSpec] = set()
    for relationship in relationships:
        target_entity_type = _normalize_key(str(relationship.get("target_entity_type") or ""))
        if not target_entity_type:
            continue
        namespace = _target_namespace_for_relationship(relationship, mappings_by_id)
        if namespace is None:
            continue
        source_columns = relationship.get("source_columns") or []
        if len(source_columns) == 1 and isinstance(source_columns[0], str):
            item = (target_entity_type, namespace, source_columns[0])
            if item not in seen:
                seen.add(item)
                specs.append(item)
    return specs


def _claim_spec_for_relationship(
    relationship: dict[str, Any],
    *,
    fact_mapping: TabularOntologyMapping,
    fact_config: dict[str, Any],
    mappings_by_id: dict[uuid.UUID, TabularOntologyMapping],
    context_spec: ContextRelationshipSpec,
) -> DocumentContextClaimSpec | None:
    context_entity_type, context_namespace_name, context_column = context_spec
    target_entity_type = _normalize_key(str(relationship.get("target_entity_type") or ""))
    if not target_entity_type or target_entity_type == context_entity_type:
        return None
    source_columns = relationship.get("source_columns") or []
    if len(source_columns) != 1 or not isinstance(source_columns[0], str):
        return None
    target_id_column = source_columns[0]
    namespace = _target_namespace_for_relationship(relationship, mappings_by_id)
    if namespace is None:
        return None
    target_name_column = _target_name_column(fact_config, target_entity_type, target_id_column)
    if target_name_column is None:
        return None
    return DocumentContextClaimSpec(
        fact_mapping_id=fact_mapping.id,
        context_entity_type=context_entity_type,
        context_namespace_name=context_namespace_name,
        context_column=context_column,
        target_entity_type=target_entity_type,
        target_namespace_name=namespace,
        target_id_column=target_id_column,
        target_name_column=target_name_column,
    )


def _target_namespace_for_relationship(
    relationship: dict[str, Any],
    mappings_by_id: dict[uuid.UUID, TabularOntologyMapping],
) -> str | None:
    raw_target_mapping_id = relationship.get("target_mapping_id")
    if not raw_target_mapping_id:
        return None
    try:
        target_mapping_id = uuid.UUID(str(raw_target_mapping_id))
    except ValueError:
        return None
    target_mapping = mappings_by_id.get(target_mapping_id)
    if target_mapping is None:
        return None
    target_columns = relationship.get("target_identity_columns") or []
    if len(target_columns) != 1 or not isinstance(target_columns[0], str):
        return None
    target_column = target_columns[0]
    for spec in compile_tabular_identifier_claim_specs(dict(target_mapping.mapping_config or {})):
        if spec.column == target_column:
            return spec.namespace_name
    return None


def _target_name_column(
    config: dict[str, Any],
    target_entity_type: str,
    target_id_column: str,
) -> str | None:
    available = _available_source_columns(config)
    prefix = _target_name_prefix(target_id_column)
    candidates = [
        f"{prefix}_name",
        f"{target_entity_type}_name",
        "display_name",
        "name",
    ]
    for candidate in candidates:
        if candidate and candidate in available:
            return candidate
    return None


def _target_name_prefix(target_id_column: str) -> str:
    prefix = target_id_column
    for suffix in ("_id", "_ror", "_url", "_qid", "_nct", "_doi", "_pmid"):
        if prefix.endswith(suffix):
            return prefix[: -len(suffix)]
    return prefix


def _available_source_columns(config: dict[str, Any]) -> set[str]:
    columns = {
        str(column) for column in config.get("identity_columns") or [] if isinstance(column, str)
    }
    if config.get("name_column"):
        columns.add(str(config["name_column"]))
    for item in config.get("property_mappings") or []:
        if isinstance(item, dict) and item.get("column"):
            columns.add(str(item["column"]))
    return columns


def _unique_context_matches(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    spec: DocumentContextClaimSpec,
) -> list[dict[str, Any]]:
    doc_entities = document_entities_with_work_context(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        context_entity_type_name=spec.context_entity_type,
        context_namespace_name=spec.context_namespace_name,
        entity_type_name=spec.target_entity_type,
        namespace_name=spec.target_namespace_name,
    )
    if not doc_entities:
        return []
    work_ids = sorted({item["work_id"] for item in doc_entities})
    health = fact_candidate_health_for_work_ids(
        session,
        tenant_id=tenant_id,
        spec=spec,
        work_ids=work_ids,
    )
    if int(health.get("source_fact_rows") or 0) <= 0:
        return []
    candidates = fact_candidates_for_work_ids(
        session,
        tenant_id=tenant_id,
        spec=spec,
        work_ids=work_ids,
    )
    candidates_by_context: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for candidate in candidates:
        key = (candidate["work_id"], name_key(candidate["matched_name"]))
        candidates_by_context.setdefault(key, []).append(candidate)

    matches: list[dict[str, Any]] = []
    for entity in doc_entities:
        context_candidates = candidates_by_context.get(
            (entity["work_id"], name_key(entity["canonical_name"])),
            [],
        )
        unique_values: dict[str, dict[str, Any]] = {}
        for candidate in context_candidates:
            try:
                normalized_value = normalize_identifier_value(
                    spec.target_namespace_name,
                    candidate["raw_value"],
                )
            except InvalidIdentityNamespaceError:
                continue
            unique_values.setdefault(normalized_value, candidate)
        if len(unique_values) != 1:
            continue
        normalized_value, candidate = next(iter(unique_values.items()))
        matches.append(
            {
                **entity,
                **candidate,
                "normalized_value": normalized_value,
            }
        )
    return matches
