"""When each of a project's connections brings data in, in one read.

A connection never syncs on its own: data enters through runs of pipelines
whose sync steps use it, on those pipelines' starts. The project's sync list
needs, for every connection the caller can see, the pipelines that sync it,
how each one starts and when it fires next, and the tables its syncs wrote
(for a spreadsheet, one per tab). Answering that per connection would cost a
request per connection and another per pipeline, so this route answers it for
the whole project at once.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.managed_pipelines.helpers import _filter_definition_audience
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.pipelines.definitions import ManagedPipelineTrigger
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.activity.connection_health import visible_connections
from backend.modules.assets.types import AssetKind
from backend.modules.managed_pipelines import list_pipeline_definitions
from backend.modules.managed_pipelines.connector_pipelines.repository import (
    connectors_synced_by_definition,
)
from backend.modules.permissions.data_access.record_admission import visible_ids

router = APIRouter(prefix="/sync-schedules")

# The only trigger settings a schedule description reads. Other settings, such
# as a webhook's, stay out of the response.
_DESCRIBED_CONFIG_KEYS = ("schedule", "timezone", "interval_minutes", "connector_id")


class SyncStart(BaseModel):
    """One way a pipeline starts: a schedule, new data on a connection, or a click."""

    trigger_type: str
    enabled: bool
    config: dict[str, Any]
    next_fire_at: datetime | None


class SyncPipeline(BaseModel):
    """A pipeline that syncs the connection, with how it starts."""

    id: uuid.UUID
    name: str
    triggers_enabled: bool
    starts: list[SyncStart]


class SyncedTable(BaseModel):
    """A table a sync of the connection wrote, such as one tab of a spreadsheet."""

    id: uuid.UUID
    name: str
    row_count: int
    updated_at: datetime


class ConnectionSyncSchedule(BaseModel):
    connector_id: uuid.UUID
    pipelines: list[SyncPipeline]
    tables: list[SyncedTable]


class ProjectSyncSchedules(BaseModel):
    """``can_see_pipelines`` is false when the caller may not read pipelines here,
    so an empty list is not mistaken for a connection nothing syncs."""

    can_see_pipelines: bool
    connections: list[ConnectionSyncSchedule]


@router.get("", response_model=ProjectSyncSchedules)
def list_project_sync_schedules(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> ProjectSyncSchedules:
    """Every connection the caller can see here, with its pipelines and the tables it wrote."""
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        connector_ids = [row.id for row in visible_connections(session, project, user)]
        tables = _tables_by_connector(session, project, connector_ids)
        can_see_pipelines = has_capability(session, project_id, user, "pipeline.read")
        pipelines = (
            _pipelines_by_connector(session, project, user, connector_ids)
            if can_see_pipelines
            else {}
        )
        return ProjectSyncSchedules(
            can_see_pipelines=can_see_pipelines,
            connections=[
                ConnectionSyncSchedule(
                    connector_id=connector_id,
                    pipelines=pipelines.get(connector_id, []),
                    tables=tables.get(connector_id, []),
                )
                for connector_id in connector_ids
            ],
        )


def _tables_by_connector(
    session: Session, project: Project, connector_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[SyncedTable]]:
    """The live tables each connection's syncs wrote that the caller can read."""
    if not connector_ids:
        return {}
    rows = session.exec(
        select(DataTable)
        .where(DataTable.project_id == project.id)
        .where(col(DataTable.connector_config_id).in_(connector_ids))
        .where(col(DataTable.archived_at).is_(None))
        .where(DataTable.status == "active")
        .where(branch_scope_clause(DataTable))
        .order_by(col(DataTable.display_name), col(DataTable.id))
    ).all()
    readable = visible_ids(session, project.id, AssetKind.DATATABLE, [row.id for row in rows])
    tables: dict[uuid.UUID, list[SyncedTable]] = {}
    for row in rows:
        if row.id not in readable or row.connector_config_id is None:
            continue
        tables.setdefault(row.connector_config_id, []).append(
            SyncedTable(
                id=row.id, name=row.display_name, row_count=row.row_count, updated_at=row.updated_at
            )
        )
    return tables


def _pipelines_by_connector(
    session: Session,
    project: Project,
    user: AuthUser,
    connector_ids: list[uuid.UUID],
) -> dict[uuid.UUID, list[SyncPipeline]]:
    """The pipelines the caller can read that sync each connection, by name."""
    syncs = connectors_synced_by_definition(session, project=project, connector_ids=connector_ids)
    if not syncs:
        return {}
    definitions = list_pipeline_definitions(
        session,
        project=project,
        where=col(ManagedPipelineDefinition.id).in_(list(syncs)),
    )
    readable = _filter_definition_audience(session, project, definitions, user)
    starts = _starts_by_definition(
        session, [definition.id for definition in readable], visible=set(connector_ids)
    )
    result: dict[uuid.UUID, list[SyncPipeline]] = {}
    for definition in sorted(readable, key=lambda item: (item.name.lower(), str(item.id))):
        pipeline = SyncPipeline(
            id=definition.id,
            name=definition.name,
            triggers_enabled=definition.triggers_enabled,
            starts=starts.get(definition.id, []),
        )
        for connector_id in syncs[definition.id]:
            result.setdefault(connector_id, []).append(pipeline)
    return result


def _starts_by_definition(
    session: Session, definition_ids: list[uuid.UUID], *, visible: set[uuid.UUID]
) -> dict[uuid.UUID, list[SyncStart]]:
    """Each definition's starts. A start that follows a connection the caller
    cannot see keeps its kind but not that connection's id."""
    if not definition_ids:
        return {}
    triggers = session.exec(
        select(ManagedPipelineTrigger)
        .where(col(ManagedPipelineTrigger.definition_id).in_(definition_ids))
        .where(branch_scope_clause(ManagedPipelineTrigger))
        .order_by(col(ManagedPipelineTrigger.trigger_key))
    ).all()
    starts: dict[uuid.UUID, list[SyncStart]] = {}
    for trigger in triggers:
        config = {
            key: value
            for key, value in (trigger.config or {}).items()
            if key in _DESCRIBED_CONFIG_KEYS
        }
        if "connector_id" in config and not _names_visible(config["connector_id"], visible):
            del config["connector_id"]
        starts.setdefault(trigger.definition_id, []).append(
            SyncStart(
                trigger_type=trigger.trigger_type,
                enabled=trigger.enabled,
                config=config,
                next_fire_at=trigger.next_fire_at,
            )
        )
    return starts


def _names_visible(value: Any, visible: set[uuid.UUID]) -> bool:
    try:
        return uuid.UUID(str(value)) in visible
    except ValueError:
        return False
