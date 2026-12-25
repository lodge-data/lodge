"""Sync source-defined semantic fact-lift contracts onto active mappings."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.lineage import latest_materialization
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    complete_projection_run,
    mark_projection_stage,
    start_projection_run,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.semantic_fact_lift.projector import (
    SemanticFactLiftProjectionSummary,
    project_semantic_fact_lifts,
)
from backend.modules.ontology.tabular_mapping.approval.relationships import (
    _ensure_relationship_types_for_proposal,
)
from backend.modules.ontology.tabular_mapping.materialization.core import (
    materialize_tabular_ontology_mapping,
)
from backend.modules.ontology.tabular_mapping.profile import latest_tabular_profile
from backend.modules.ontology.tabular_mapping.proposals import (
    source_defined_tabular_mapping_config,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)


@dataclass
class SemanticFactLiftSourceSyncResult:
    mapping_id: uuid.UUID
    datatable_id: uuid.UUID
    entity_type: str
    status: str
    added_lifts: int = 0
    materialization_run_id: uuid.UUID | None = None
    materialization_status: str | None = None
    projection_run_id: uuid.UUID | None = None
    semantic_relationship_count: int | None = None
    relationship_count: int | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def source_defined_semantic_fact_lift_candidates(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types: Iterable[str] = (),
    mapping_ids: Iterable[uuid.UUID] = (),
    limit: int | None = None,
) -> list[TabularOntologyMapping]:
    """Return active mappings that may need source-defined semantic lift sync."""

    wanted_entity_types = {str(item).strip() for item in entity_types if str(item).strip()}
    wanted_mapping_ids = set(mapping_ids)
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .order_by(
            col(TabularOntologyMapping.approved_at).asc(),
            col(TabularOntologyMapping.id).asc(),
        )
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
    if wanted_mapping_ids:
        stmt = stmt.where(col(TabularOntologyMapping.id).in_(wanted_mapping_ids))
    rows = list(session.exec(stmt).all())
    filtered = [
        row
        for row in rows
        if not wanted_entity_types
        or str((row.mapping_config or {}).get("entity_type") or "").strip() in wanted_entity_types
    ]
    if limit is not None:
        return filtered[:limit]
    return filtered


def sync_source_defined_semantic_fact_lifts_for_mapping(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    materialize: bool,
    project_existing: bool = False,
    allow_stale_schema: bool = False,
) -> SemanticFactLiftSourceSyncResult:
    """Merge missing source-defined semantic fact lifts into one active mapping."""

    current_config = dict(mapping.mapping_config or {})
    result = SemanticFactLiftSourceSyncResult(
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        entity_type=str(current_config.get("entity_type") or ""),
        status="skipped",
    )
    datatable = session.get(DataTable, mapping.datatable_id)
    if datatable is None:
        result.reason = "datatable_missing"
        return result
    profile = latest_tabular_profile(session, datatable=datatable, tenant_id=tenant_id)
    if profile is None:
        result.reason = "profile_missing"
        return result
    source_config = source_defined_tabular_mapping_config(
        session,
        datatable=datatable,
        profile=profile,
        tenant_id=tenant_id,
    )
    if source_config is None:
        result.reason = "source_definition_missing"
        return result
    source_entity_type = str(source_config.get("entity_type") or "").strip()
    if source_entity_type != result.entity_type:
        result.reason = "source_entity_type_mismatch"
        return result
    source_lifts = _supported_source_lifts(
        source_config.get("semantic_fact_lifts") or [],
        current_config.get("relationship_mappings") or [],
    )
    if not source_lifts:
        result.reason = "semantic_fact_lifts_missing"
        return result
    merged_lifts, added_lifts, conflict = _merge_lifts(
        current_config.get("semantic_fact_lifts") or [],
        source_lifts,
    )
    if conflict is not None:
        result.status = "error"
        result.reason = conflict
        return result
    if added_lifts == 0:
        result.status = "unchanged"
    else:
        next_config = {**current_config, "semantic_fact_lifts": merged_lifts}
        _ensure_relationship_types_for_proposal(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            mapping_config=next_config,
            actor_id=actor_id,
        )
        validate_tabular_ontology_mapping(
            session,
            datatable=datatable,
            tenant_id=tenant_id,
            mapping_config=next_config,
            allow_stale_schema=allow_stale_schema,
        )
        mapping.mapping_config = next_config
        session.add(mapping)
        session.flush()
        result.status = "updated"
        result.added_lifts = added_lifts
    if materialize and result.status in {"updated", "unchanged"}:
        run = materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            actor_id=actor_id,
            allow_stale_schema=allow_stale_schema,
            materialization_context={"source_defined_semantic_fact_lift_sync": True},
        )
        result.materialization_run_id = run.id
        result.materialization_status = run.status
        result.relationship_count = run.relationship_count
        if run.status != "completed":
            result.status = "materialization_failed"
            result.reason = run.failures[0]["error"] if run.failures else "materialization_failed"
    elif project_existing and result.status in {"updated", "unchanged"}:
        projection_run, summary = project_existing_semantic_fact_lifts_for_mapping(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            actor_id=actor_id,
            allow_stale_schema=allow_stale_schema,
        )
        result.projection_run_id = projection_run.id
        result.semantic_relationship_count = summary.relationships
        result.relationship_count = summary.relationships
        result.status = "projected"
    return result


def project_existing_semantic_fact_lifts_for_mapping(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    allow_stale_schema: bool = False,
) -> tuple[OntologyProjectionRun, SemanticFactLiftProjectionSummary]:
    """Project semantic fact lifts from already materialized fact/entity rows."""

    validation = validate_tabular_ontology_mapping(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        mapping_config=dict(mapping.mapping_config or {}),
        allow_stale_schema=allow_stale_schema,
    )
    fact_entity_ids = _materialized_fact_entity_ids(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        entity_type=validation.entity_type,
    )
    projection_run, relationship_envelope = _start_semantic_lift_projection_run(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        actor_id=actor_id,
    )
    summary = project_semantic_fact_lifts(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        relationship_projection_envelope=relationship_envelope,
        fact_entity_ids=fact_entity_ids,
        specs=validation.semantic_fact_lifts,
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="entity_projection",
        status="skipped",
        details={"reason": "source-defined semantic fact-lift sync reuses existing facts"},
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="deterministic_relationship_projection",
        status="completed",
        details={
            "direct_relationships": 0,
            "semantic_fact_lift_relationships": summary.relationships,
            "semantic_fact_lift_skipped_missing_role": summary.skipped_missing_role,
            "semantic_fact_lift_skipped_missing_endpoint": summary.skipped_missing_endpoint,
            "semantic_fact_lift_skipped_self_relationship": summary.skipped_self_relationship,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="stale_cleanup",
        status="completed",
        details={
            "stale_semantic_fact_lift_relationship_contributions": (
                summary.stale_relationship_contribution_count
            ),
            "stale_semantic_fact_lift_edges": summary.stale_relationship_edge_count,
            "semantic_fact_lift_scopes_cleaned": summary.scopes_cleaned,
        },
    )
    complete_projection_run(
        session,
        projection_run,
        metadata={
            "relationship_count": summary.relationships,
            "semantic_fact_lift_relationship_count": summary.relationships,
            "source_defined_semantic_fact_lift_sync": True,
        },
    )
    return projection_run, summary


def _supported_source_lifts(
    raw_lifts: Any,
    raw_relationship_mappings: Any,
) -> list[dict[str, Any]]:
    if not isinstance(raw_lifts, list):
        return []
    relationship_types = {
        str(item.get("relationship_type") or "").strip()
        for item in raw_relationship_mappings
        if isinstance(item, Mapping)
    }
    supported: list[dict[str, Any]] = []
    for raw_lift in raw_lifts:
        if not isinstance(raw_lift, Mapping):
            continue
        roles = raw_lift.get("endpoint_roles")
        if not isinstance(roles, Mapping) or not roles:
            continue
        if all(
            isinstance(role, Mapping)
            and str(role.get("relationship_type") or "").strip() in relationship_types
            for role in roles.values()
        ):
            supported.append(dict(raw_lift))
    return supported


def _materialized_fact_entity_ids(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> set[uuid.UUID]:
    stmt = (
        select(EntityTabularContribution.entity_id)
        .join(Entity, col(Entity.id) == col(EntityTabularContribution.entity_id))
        .where(col(EntityTabularContribution.mapping_id) == mapping.id)
        .where(col(EntityTabularContribution.project_id) == mapping.project_id)
        .where(col(EntityTabularContribution.entity_id).is_not(None))
        .where(col(Entity.project_id) == mapping.project_id)
        .where(col(Entity.entity_type) == entity_type)
        .where(col(Entity.archived_at).is_(None))
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id).is_(None))
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id) == tenant_id)
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    return {entity_id for entity_id in session.exec(stmt).all() if entity_id is not None}


def _start_semantic_lift_projection_run(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
) -> tuple[OntologyProjectionRun, ProjectionEnvelope]:
    source_materialization = latest_materialization(
        session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=datatable.id,
        tenant_id=tenant_id,
    )
    projection_run, envelope = start_projection_run(
        session,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        source_materialization_id=source_materialization.id if source_materialization else None,
        trigger_kind="source_defined_semantic_fact_lift_sync",
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_write_scope(mapping.id),
        actor_id=actor_id,
        metadata={
            "deterministic_relationship_projector_key": TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
            "semantic_fact_lift_projector_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
            "mapping_id": str(mapping.id),
            "mapping_version": mapping.version,
            "schema_fingerprint": mapping.schema_fingerprint,
            "source_transaction_id": str(datatable.live_transaction_id)
            if datatable.live_transaction_id
            else None,
            "source_defined_semantic_fact_lift_sync": True,
        },
        stage_statuses={
            "entity_projection": {"status": "skipped"},
            "deterministic_relationship_projection": {"status": "running"},
            "stale_cleanup": {"status": "pending"},
        },
    )
    relationship_envelope = ProjectionEnvelope(
        run_id=envelope.run_id,
        project_id=envelope.project_id,
        tenant_id=envelope.tenant_id,
        project_branch_id=envelope.project_branch_id,
        source=envelope.source,
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_write_scope(mapping.id),
        actor_id=envelope.actor_id,
        confidence=envelope.confidence,
        review_status=envelope.review_status,
    )
    return projection_run, relationship_envelope


def _merge_lifts(
    current_lifts: Any,
    source_lifts: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int, str | None]:
    if not isinstance(current_lifts, list):
        return [], 0, "semantic_fact_lifts_not_list"
    merged = [dict(item) for item in current_lifts if isinstance(item, Mapping)]
    by_key = {str(item.get("key") or ""): item for item in merged}
    added = 0
    for lift in source_lifts:
        key = str(lift.get("key") or "")
        existing = by_key.get(key)
        if existing is not None:
            if existing != lift:
                return merged, added, f"semantic_fact_lift_conflict:{key}"
            continue
        merged.append(lift)
        by_key[key] = lift
        added += 1
    return merged, added, None


__all__ = [
    "SemanticFactLiftSourceSyncResult",
    "project_existing_semantic_fact_lifts_for_mapping",
    "source_defined_semantic_fact_lift_candidates",
    "sync_source_defined_semantic_fact_lifts_for_mapping",
]
