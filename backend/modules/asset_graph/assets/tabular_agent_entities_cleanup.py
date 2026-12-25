"""Stale row-agent projection detection and cleanup."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, delete, select

from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED, Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph.assets.tabular_agent_entities_control import (
    execution_started_at_text,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.foreign_inbound import (
    SOURCE_ROW_REMOVED_REASON,
    tombstone_archived_with_inbound_links,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
    RemovedSource,
    unsupported_by_group,
)
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_for_inactivated_entities,
)
from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    tabular_agent_entity_write_scope,
)

STALE_PROJECTION_RUNNING_TIMEOUT = timedelta(minutes=30)


def row_agent_projection_skip_reason(
    session,
    datatable: DataTable,
    *,
    request_fingerprint: str | None = None,
) -> str | None:
    source_transaction_id = (
        str(datatable.live_transaction_id) if datatable.live_transaction_id else None
    )
    write_scope = tabular_agent_entity_write_scope(datatable.id)
    stmt = (
        select(OntologyProjectionRun)
        .where(col(OntologyProjectionRun.project_id) == datatable.project_id)
        .where(col(OntologyProjectionRun.source_asset_kind) == AssetKind.DATATABLE.value)
        .where(col(OntologyProjectionRun.source_asset_id) == datatable.id)
        .where(col(OntologyProjectionRun.write_scope) == write_scope)
        .order_by(col(OntologyProjectionRun.started_at).desc())
        .limit(20)
    )
    if datatable.tenant_id is None:
        stmt = stmt.where(col(OntologyProjectionRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyProjectionRun.tenant_id) == datatable.tenant_id)

    for run in session.scalars(stmt):
        metadata = run.metadata_json if isinstance(run.metadata_json, Mapping) else {}
        if source_transaction_id and metadata.get("source_transaction_id") != source_transaction_id:
            continue
        if run.status == "running":
            raw_execution = metadata.get("asset_graph_execution_id")
            if raw_execution:
                execution = session.get(AssetGraphExecution, uuid.UUID(str(raw_execution)))
                is_live = (
                    execution is not None
                    and execution.status == "running"
                    and execution.cancel_requested_at is None
                    and execution.attempts == metadata.get("asset_graph_execution_attempt")
                    and execution.last_started_at is not None
                    and execution_started_at_text(execution.last_started_at)
                    == metadata.get("asset_graph_execution_started_at")
                )
            else:
                is_live = not is_stale_projection_run(run)
            if is_live:
                return "row-agent ontology projection is already running for this DataTable"
            mark_stale_projection_run(session, run)
        if (
            request_fingerprint
            and metadata.get("row_agent_request_fingerprint") != request_fingerprint
        ):
            return None
        if run.status == "completed":
            return "row-agent ontology projection already consumed the current DataTable"
        # A later partial/failed attempt may already have changed the output.
        # An older success cannot certify the current output population.
        return None
    return None


def is_stale_projection_run(run: OntologyProjectionRun) -> bool:
    started_at = run.started_at
    if started_at is None:
        return True
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    return started_at + STALE_PROJECTION_RUNNING_TIMEOUT <= datetime.now(timezone.utc)


def mark_stale_projection_run(session: Session, run: OntologyProjectionRun) -> None:
    statuses = dict(run.stage_statuses or {})
    for stage, value in list(statuses.items()):
        if isinstance(value, Mapping) and value.get("status") == "running":
            next_value = dict(value)
            next_value["status"] = "failed"
            next_value["reason"] = "stale running projection was superseded by a later run"
            statuses[stage] = next_value
    run.stage_statuses = statuses
    run.status = "failed"
    run.completed_at = datetime.now(timezone.utc)
    run.failure_summary = "Stale running projection was superseded by a later row-agent run."
    session.add(run)
    session.commit()


def has_active_row_agent_contributions(session, datatable: DataTable) -> bool:
    write_scope = tabular_agent_entity_write_scope(datatable.id)
    stmt = (
        select(OntologyEntityContribution.id)
        .where(col(OntologyEntityContribution.project_id) == datatable.project_id)
        .where(col(OntologyEntityContribution.source_asset_kind) == AssetKind.DATATABLE.value)
        .where(col(OntologyEntityContribution.source_asset_id) == datatable.id)
        .where(col(OntologyEntityContribution.write_scope) == write_scope)
        .where(col(OntologyEntityContribution.canonical_entity_id).is_not(None))
        .limit(1)
    )
    if datatable.tenant_id is None:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id) == datatable.tenant_id)
    return session.scalar(stmt) is not None


def empty_cleanup() -> dict[str, int]:
    return {
        "source_contributions_deleted": 0,
        "property_provenance_deleted": 0,
        "entities_archived": 0,
    }


def cleanup_stale_row_agent_contributions(
    session,
    datatable: DataTable,
    *,
    active_contribution_keys: set[str],
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, int]:
    write_scope = tabular_agent_entity_write_scope(datatable.id)
    if check_cancelled:
        check_cancelled()
    stmt = (
        select(OntologyEntityContribution)
        .where(col(OntologyEntityContribution.project_id) == datatable.project_id)
        .where(col(OntologyEntityContribution.source_asset_kind) == AssetKind.DATATABLE.value)
        .where(col(OntologyEntityContribution.source_asset_id) == datatable.id)
        .where(col(OntologyEntityContribution.write_scope) == write_scope)
    )
    if datatable.tenant_id is None:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id) == datatable.tenant_id)
    rows = [
        row
        for row in session.scalars(stmt).all()
        if row.contribution_key not in active_contribution_keys
    ]
    entity_ids = {row.canonical_entity_id for row in rows if row.canonical_entity_id is not None}
    for index, row in enumerate(rows):
        if check_cancelled and index % 200 == 0:
            check_cancelled()
        session.delete(row)

    archived = 0

    archived_entity_ids: list[uuid.UUID] = []
    property_provenance_deleted = 0
    unsupported: set[uuid.UUID] = set()
    for entity_id in entity_ids:
        if check_cancelled:
            check_cancelled()
        if not has_other_source_contribution(
            session,
            entity_id=entity_id,
            source_rows=rows,
            tenant_id=datatable.tenant_id,
        ):
            unsupported.add(entity_id)
    # The removed rows are deleted, so any evidence left keeps a merged record.
    session.flush()
    for entity_id in sorted(
        unsupported_by_group(
            session,
            project_id=datatable.project_id,
            unsupported=unsupported,
            produced=entity_ids,
            removed=RemovedSource(edits_keep=True),
        ),
        key=str,
    ):
        if check_cancelled:
            check_cancelled()
        delete_result = session.exec(
            delete(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.entity_id) == entity_id)
            .where(col(OntologyPropertyProvenance.source_kind) == AssetKind.DATATABLE.value)
            .where(col(OntologyPropertyProvenance.source_id) == datatable.id)
            .where(col(OntologyPropertyProvenance.write_scope) == write_scope)
        )
        property_provenance_deleted += int(getattr(delete_result, "rowcount", 0) or 0)
        entity = session.get(Entity, entity_id)
        if entity is not None and entity.project_id == datatable.project_id:
            if entity.archived_at is None:
                entity.archived_at = utcnow()
                entity.archived_reason = ARCHIVE_REASON_SOURCE_REMOVED
            session.add(entity)
            archived += 1
            archived_entity_ids.append(entity.id)
    supersede_open_decisions_for_inactivated_entities(
        session,
        entity_ids=archived_entity_ids,
        note="superseded because the entity was removed with its datatable rows",
    )
    session.flush()
    tombstone_archived_with_inbound_links(
        session, datatable.project_id, archived_entity_ids, reason=SOURCE_ROW_REMOVED_REASON
    )
    return {
        "source_contributions_deleted": len(rows),
        "property_provenance_deleted": property_provenance_deleted,
        "entities_archived": archived,
    }


def has_other_source_contribution(
    session,
    *,
    entity_id: uuid.UUID,
    source_rows: list[OntologyEntityContribution],
    tenant_id: uuid.UUID | None,
) -> bool:
    source_ids = {row.id for row in source_rows}
    stmt = select(OntologyEntityContribution.id).where(
        col(OntologyEntityContribution.canonical_entity_id) == entity_id
    )
    if source_ids:
        stmt = stmt.where(~col(OntologyEntityContribution.id).in_(source_ids))
    if tenant_id is None:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id) == tenant_id)
    return session.scalar(stmt.limit(1)) is not None


def utcnow():
    from backend.models.base import utcnow as model_utcnow

    return model_utcnow()
