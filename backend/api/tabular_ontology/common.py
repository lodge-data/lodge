"""Shared helpers for tabular ontology API routes."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import col, select

from backend.api.deps import verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMappingRead,
    TabularOntologyMaterializationRun,
    TabularOntologyProjectorLastRunRead,
    TabularOntologyProjectorStatusRead,
    TabularOntologyProposal,
    TabularOntologyRelationshipProjectorStatusRead,
)
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
    TabularOntologyMappingPurgeRunRead,
)
from backend.models.tables.tabular_ontology_schemas import committed_counts_unavailable_reason
from backend.modules.assets import AssetKind
from backend.modules.lineage import latest_materialization
from backend.modules.ontology.projection.runner import (
    PROJECTION_POLICY_DISABLED,
    resolve_projection_policy,
)
from backend.modules.ontology.projection_registry import get_ontology_projector
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.tabular_mapping import (
    MappingValidationError,
    schema_fingerprint,
    validate_tabular_ontology_mapping,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import TARGET_PROJECT_KEY
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    SOURCE_RECORD_PROJECT_KEY,
    identifier_target_namespace,
    source_record_type,
)
from backend.modules.ontology.tabular_mapping.lineage import (
    current_reference_ids,
    mapping_dependency_ids,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    TABULAR_ENTITY_PROJECTOR_KEY,
    tabular_entity_projector_id,
)


def _tenant_filter(stmt, model, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


def _table_or_404(
    session,
    *,
    table_id: uuid.UUID,
    user: AuthUser,
) -> tuple[DataTable, Project]:
    table = visible_scoped_row_or_none(session, DataTable, table_id)
    if table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    project = verify_project_access(
        session, table.project_id, user, capability="asset.read.content"
    )
    if table.tenant_id != project.tenant_id:
        raise HTTPException(status_code=404, detail="Table not found")
    return table, project


def _proposal_or_404(
    session,
    *,
    proposal_id: uuid.UUID,
    user: AuthUser,
) -> tuple[TabularOntologyProposal, DataTable, Project]:
    proposal = session.get(TabularOntologyProposal, proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    table = visible_scoped_row_or_none(session, DataTable, proposal.datatable_id)
    if table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    project = verify_project_access(
        session, proposal.project_id, user, capability="ontology.build.read"
    )
    if (
        proposal.tenant_id != project.tenant_id
        or table.tenant_id != project.tenant_id
        or table.project_id != proposal.project_id
    ):
        raise HTTPException(status_code=404, detail="Proposal not found")
    return proposal, table, project


def _mapping_or_404(
    session,
    *,
    mapping_id: uuid.UUID,
    user: AuthUser,
    capability: str = "ontology.build.read",
) -> tuple[TabularOntologyMapping, DataTable, Project]:
    mapping = visible_scoped_row_or_none(session, TabularOntologyMapping, mapping_id)
    if mapping is None:
        raise HTTPException(status_code=404, detail="Mapping not found")
    table = visible_scoped_row_or_none(session, DataTable, mapping.datatable_id)
    if table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    verify_project_capability(session, mapping.project_id, user, capability)
    project = session.get(Project, mapping.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if (
        mapping.tenant_id != project.tenant_id
        or table.tenant_id != project.tenant_id
        or table.project_id != mapping.project_id
    ):
        raise HTTPException(status_code=404, detail="Mapping not found")
    return mapping, table, project


def _string_list(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _relationship_mapping_count(config: dict[str, Any] | None) -> int:
    raw = (config or {}).get("relationship_mappings")
    return len(raw) if isinstance(raw, list) else 0


def _missing_projector_required_fields(
    *,
    config: dict[str, Any],
    available_columns: set[str],
) -> list[str]:
    missing: list[str] = []
    identity_columns = _string_list(config.get("identity_columns"))
    if not identity_columns:
        missing.append("identity_columns")
    for column in identity_columns:
        if column not in available_columns:
            missing.append(f"identity_columns.{column}")
    aggregation = str(config.get("aggregation") or "row_per_entity")
    if aggregation == "latest_per_identity":
        recency = str(config.get("latest_recency_column") or "").strip()
        if not recency:
            missing.append("latest_recency_column")
        elif recency not in available_columns:
            missing.append(f"latest_recency_column.{recency}")
    if aggregation == "time_series":
        time_series_properties = config.get("time_series_properties")
        if not isinstance(time_series_properties, list) or not time_series_properties:
            missing.append("time_series_properties")
    return missing


def _preview_entity_count(
    *,
    datatable: DataTable,
    aggregation: str,
    identity_columns: list[str],
) -> tuple[int | None, bool]:
    if aggregation == "row_per_entity":
        return int(datatable.row_count or 0), False
    if not identity_columns:
        return None, False
    return int(datatable.row_count or 0), True


def _relationship_projector_statuses(
    session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    last_run: TabularOntologyMaterializationRun | None,
) -> list[TabularOntologyRelationshipProjectorStatusRead]:
    raw = (mapping.mapping_config or {}).get("relationship_mappings")
    if not isinstance(raw, list):
        return []
    projector = get_ontology_projector(TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY)
    current_targets = current_reference_ids(
        session,
        mapping_dependency_ids(mapping.mapping_config or {}),
        project_id=mapping.project_id,
        tenant_id=mapping.tenant_id,
    )
    statuses: list[TabularOntologyRelationshipProjectorStatusRead] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        relationship_type = str(item.get("relationship_type") or "").strip()
        source_columns = _string_list(item.get("source_columns"))
        target_identity_columns = _string_list(item.get("target_identity_columns"))
        target_mapping_id = _uuid_or_none(item.get("target_mapping_id"))
        target_entity_type = str(item.get("target_entity_type") or "").strip() or None
        statuses.append(
            TabularOntologyRelationshipProjectorStatusRead(
                projector_key=projector.key,
                projector_id=tabular_relationship_projector_id(mapping.id),
                projector_label=projector.label,
                projection_stage=projector.stage,
                relationship_type=relationship_type,
                source_columns=source_columns,
                target_mapping_id=target_mapping_id,
                current_target_mapping_id=current_targets.get(target_mapping_id)
                if target_mapping_id is not None
                else None,
                target_identity_columns=target_identity_columns,
                target_entity_type=target_entity_type,
                target_identifier_namespace=identifier_target_namespace(item),
                source_record_entity_type=source_record_type(item),
                source_record_project_id=_uuid_or_none(item.get(SOURCE_RECORD_PROJECT_KEY)),
                target_project_id=_uuid_or_none(item.get(TARGET_PROJECT_KEY)),
                preview_relationship_count=int(datatable.row_count or 0),
                preview_relationship_count_is_upper_bound=True,
                stale_cleanup_scope=tabular_relationship_write_scope(mapping.id),
                graph_diff_summary={
                    "last_run_relationship_count": (
                        last_run.relationship_count if last_run is not None else None
                    ),
                    "cleanup_scope": tabular_relationship_write_scope(mapping.id),
                },
            )
        )
    return statuses


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _last_run_for_mapping(
    session,
    *,
    mapping_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyMaterializationRun | None:
    stmt = (
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id) == mapping_id)
        .order_by(
            col(TabularOntologyMaterializationRun.started_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .limit(1)
    )
    stmt = _tenant_filter(stmt, TabularOntologyMaterializationRun, tenant_id)
    return session.scalars(stmt).one_or_none()


def _projection_run_for_materialization(
    session,
    *,
    materialization_run_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> OntologyProjectionRun | None:
    stmt = (
        select(OntologyProjectionRun)
        .where(
            # The ->> form matches ix_ontology_projection_runs_tabular_run. A
            # containment test cannot use it and filtered every tenant run,
            # 0.4s per mapping on each project mapping list.
            col(OntologyProjectionRun.metadata_json)["tabular_materialization_run_id"].astext
            == str(materialization_run_id)
        )
        .order_by(
            col(OntologyProjectionRun.started_at).desc(),
            col(OntologyProjectionRun.id).desc(),
        )
        .limit(1)
    )
    stmt = _tenant_filter(stmt, OntologyProjectionRun, tenant_id)
    return session.scalars(stmt).first()


def _tabular_projector_status(
    session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    project: Project,
) -> TabularOntologyProjectorStatusRead:
    config = dict(mapping.mapping_config or {})
    identity_columns = _string_list(config.get("identity_columns"))
    aggregation = str(config.get("aggregation") or "row_per_entity")
    available_columns = {
        str(column.get("name"))
        for column in datatable.columns or []
        if isinstance(column, dict) and isinstance(column.get("name"), str)
    }
    missing_fields = _missing_projector_required_fields(
        config=config,
        available_columns=available_columns,
    )
    validation_errors: list[str] = []
    try:
        service_validation = validate_tabular_ontology_mapping(
            session,
            datatable=datatable,
            tenant_id=project.tenant_id,
            mapping_config=config,
            allow_stale_schema=False,
        )
        identity_columns = service_validation.identity_columns
        aggregation = service_validation.aggregation
    except MappingValidationError as exc:
        validation_errors.append(str(exc))

    policy = resolve_projection_policy(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        target_asset_key="tabular_ontology",
    )
    source_materialization = latest_materialization(
        session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=datatable.id,
        tenant_id=project.tenant_id,
    )
    preview_count, preview_is_upper_bound = _preview_entity_count(
        datatable=datatable,
        aggregation=aggregation,
        identity_columns=identity_columns,
    )
    last_run = _last_run_for_mapping(
        session,
        mapping_id=mapping.id,
        tenant_id=project.tenant_id,
    )
    projection_run = (
        _projection_run_for_materialization(
            session,
            materialization_run_id=last_run.id,
            tenant_id=project.tenant_id,
        )
        if last_run is not None
        else None
    )
    projection_stage_statuses = {}
    if projection_run is not None:
        projection_stage_statuses = projection_run.stage_statuses or {}
    schema_current = config.get("schema_fingerprint") == schema_fingerprint(datatable)
    graph_eligible = (
        mapping.status == "active"
        and policy.mode != PROJECTION_POLICY_DISABLED
        and not missing_fields
        and not validation_errors
    )
    if mapping.status != "active":
        graph_reason = f"Mapping is {mapping.status}, not active."
    elif policy.mode == PROJECTION_POLICY_DISABLED:
        graph_reason = "Projection policy is disabled."
    elif validation_errors:
        graph_reason = validation_errors[0]
    elif missing_fields:
        graph_reason = f"Missing required fields: {', '.join(missing_fields)}."
    elif source_materialization is None:
        graph_reason = "Ready; no source materialization checkpoint has been recorded yet."
    else:
        graph_reason = "Ready for the selected source materialization checkpoint."

    projector = get_ontology_projector(TABULAR_ENTITY_PROJECTOR_KEY)
    return TabularOntologyProjectorStatusRead(
        projector_key=projector.key,
        projector_id=tabular_entity_projector_id(mapping.id),
        projector_label=projector.label,
        projection_stage=projector.stage,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=datatable.id,
        source_materialization_id=source_materialization.id if source_materialization else None,
        graph_eligible=graph_eligible,
        graph_eligible_reason=graph_reason,
        policy_id=policy.policy_id,
        policy_mode=policy.mode,
        dispatches_on_event=policy.dispatches_on_event,
        stage_order=list(policy.stage_order),
        checkpoint_asset_keys=list(policy.checkpoint_asset_keys),
        identity_columns=identity_columns,
        aggregation=aggregation,
        schema_current=schema_current,
        missing_required_fields=missing_fields,
        validation_errors=validation_errors,
        preview_entity_count=preview_count,
        preview_entity_count_is_upper_bound=preview_is_upper_bound,
        relationship_mapping_count=_relationship_mapping_count(config),
        relationship_projectors=_relationship_projector_statuses(
            session,
            mapping=mapping,
            datatable=datatable,
            last_run=last_run,
        ),
        last_run=(
            TabularOntologyProjectorLastRunRead(
                id=last_run.id,
                status=last_run.status,
                projection_run_id=projection_run.id if projection_run is not None else None,
                projection_status=projection_run.status if projection_run is not None else None,
                stage_statuses=projection_stage_statuses,
                started_at=last_run.started_at,
                completed_at=last_run.completed_at,
                **_last_run_counts(last_run),
            )
            if last_run is not None
            else None
        ),
    )


def _last_run_counts(run: TabularOntologyMaterializationRun) -> dict[str, Any]:
    reason = committed_counts_unavailable_reason(run.status, run.execution_options)
    if reason is not None:
        return {
            "row_count": None,
            "entity_count": None,
            "relationship_count": None,
            "failed_row_count": None,
            "counts_unavailable_reason": reason,
        }
    return {
        "row_count": run.row_count,
        "entity_count": run.entity_count,
        "relationship_count": run.relationship_count,
        "failed_row_count": run.failed_row_count,
    }


def _mapping_read(
    session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    project: Project,
    latest_purge_run: dict[str, Any] | None = None,
) -> TabularOntologyMappingRead:
    payload = TabularOntologyMappingRead.model_validate(mapping)
    payload.projector_status = _tabular_projector_status(
        session,
        mapping=mapping,
        datatable=datatable,
        project=project,
    )
    payload.latest_purge_run = latest_purge_run
    return payload


def _latest_purge_run_payload(
    session, *, mapping: TabularOntologyMapping, project: Project
) -> dict[str, Any] | None:
    stmt = (
        select(TabularOntologyMappingPurgeRun)
        .where(col(TabularOntologyMappingPurgeRun.mapping_id) == mapping.id)
        .order_by(
            col(TabularOntologyMappingPurgeRun.created_at).desc(),
            col(TabularOntologyMappingPurgeRun.id).desc(),
        )
        .limit(1)
    )
    latest = session.exec(
        _tenant_filter(stmt, TabularOntologyMappingPurgeRun, project.tenant_id)
    ).first()
    if latest is None:
        return None
    return TabularOntologyMappingPurgeRunRead.model_validate(latest).model_dump(mode="json")
