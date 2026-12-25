"""Which pipelines sync a connection: one predicate every reader shares."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import String, cast
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineNodeType,
)
from backend.models.projects.projects import Project

# What makes a node a sync step that runs: every reader below shares this rule.
_ENABLED_SYNC_STEP = (
    ManagedPipelineNode.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value,
    ManagedPipelineNode.enabled == True,  # noqa: E712
)
_SYNCED_CONNECTOR = ManagedPipelineNode.config["connector_id"].as_string()


def _connector_text(connector_id: Any) -> Any:
    """A connection id as the text sync steps store it; a SQL column is cast."""
    if isinstance(connector_id, (str, uuid.UUID)):
        return str(connector_id)
    return cast(connector_id, String)


def syncs_connector(definition_id: Any, connector_id: Any) -> ColumnElement[bool]:
    """EXISTS: the definition has an enabled sync step for the connection.

    Both arguments may be values or SQL columns, so the predicate works for one
    connection and correlated over many.
    """
    connector = _connector_text(connector_id)
    return (
        select(ManagedPipelineNode.id)
        .where(col(ManagedPipelineNode.definition_id) == definition_id)
        .where(*_ENABLED_SYNC_STEP)
        .where(_SYNCED_CONNECTOR == connector)
        .exists()
    )


def connector_sync_steps(
    session: Session, *, definition_id: uuid.UUID, connector_id: uuid.UUID
) -> list[str]:
    """The keys of the definition's enabled sync steps for the connection, sorted."""
    return sorted(
        session.exec(
            select(ManagedPipelineNode.node_key)
            .where(ManagedPipelineNode.definition_id == definition_id)
            .where(*_ENABLED_SYNC_STEP)
            .where(_SYNCED_CONNECTOR == str(connector_id))
        ).all()
    )


def connectors_synced_by_definition(
    session: Session, *, project: Project, connector_ids: list[uuid.UUID]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """For each project definition with an enabled sync step for any of the
    connections, which of them it syncs. One query for many connections."""
    if not connector_ids:
        return {}
    rows = session.exec(
        select(ManagedPipelineNode.definition_id, _SYNCED_CONNECTOR)
        .join(
            ManagedPipelineDefinition,
            col(ManagedPipelineDefinition.id) == col(ManagedPipelineNode.definition_id),
        )
        .where(ManagedPipelineDefinition.project_id == project.id)
        .where(ManagedPipelineDefinition.tenant_id == project.tenant_id)
        .where(*_ENABLED_SYNC_STEP)
        .where(_SYNCED_CONNECTOR.in_([str(connector_id) for connector_id in connector_ids]))
    ).all()
    synced: dict[uuid.UUID, set[uuid.UUID]] = {}
    for definition_id, connector_id in rows:
        synced.setdefault(definition_id, set()).add(uuid.UUID(connector_id))
    return synced


def definitions_syncing(
    session: Session, *, project: Project, connector_id: uuid.UUID
) -> list[ManagedPipelineDefinition]:
    """Non-archived definitions in the project that sync the connection, newest change first."""
    return list(
        session.exec(
            select(ManagedPipelineDefinition)
            .where(ManagedPipelineDefinition.project_id == project.id)
            .where(ManagedPipelineDefinition.tenant_id == project.tenant_id)
            .where(col(ManagedPipelineDefinition.archived_at).is_(None))
            .where(syncs_connector(col(ManagedPipelineDefinition.id), connector_id))
            .order_by(col(ManagedPipelineDefinition.updated_at).desc())
        ).all()
    )


def _find_active_connector_definition(
    session: Session,
    *,
    project: Project,
    connector_id: uuid.UUID,
) -> Optional[ManagedPipelineDefinition]:
    found = definitions_syncing(session, project=project, connector_id=connector_id)
    return found[0] if found else None


def connector_busy(connector_id: Any) -> ColumnElement[bool]:
    """EXISTS: a pipeline run with a sync step for the connection, or a sync, is still open."""
    from sqlalchemy import or_

    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode

    connector = _connector_text(connector_id)
    open_run = (
        select(ManagedPipelineRunNode.id)
        .join(
            ManagedPipelineNode, col(ManagedPipelineNode.id) == col(ManagedPipelineRunNode.node_id)
        )
        .join(ManagedPipelineRun, col(ManagedPipelineRun.id) == col(ManagedPipelineRunNode.run_id))
        .where(col(ManagedPipelineRun.status).in_(["pending", "running"]))
        .where(ManagedPipelineNode.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value)
        .where(ManagedPipelineNode.config["connector_id"].as_string() == connector)
        .exists()
    )
    open_job = (
        select(IngestionJob.id)
        .where(col(IngestionJob.connector_id) == connector_id)
        .where(col(IngestionJob.status).in_(["pending", "running"]))
        .exists()
    )
    return or_(open_run, open_job)
