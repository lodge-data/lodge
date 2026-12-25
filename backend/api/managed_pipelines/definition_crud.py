"""Definition CRUD and lifecycle routes for managed-pipeline admin APIs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, col, delete, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import (
    has_tenant_capability,
    require_project_confined_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.managed_pipelines.contracts import (
    ConnectorDownstreamTransformRequest,
    ManagedPipelineNodeTypeResponse,
    PipelineOutputDestination,
    StepOutputDestination,
)
from backend.api.managed_pipelines.helpers import (
    _definition_read,
    _filter_definition_audience,
    _load_definition_project,
    _to_http_error,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.assets.folders import AssetFolder
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.definitions import ManagedPipelineDefinitionVersion
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionRead,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineDefinitionVersionRead,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.snapshots import WorkspaceSnapshot
from backend.modules.library.destinations import automation_folder, usable_output_folder
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    add_downstream_transform_to_connector_pipeline,
    archive_pipeline_definition,
    create_pipeline_definition,
    list_pipeline_definitions,
    set_pipeline_triggers_enabled,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.definitions.output_folder import step_destinations
from backend.modules.managed_pipelines.nodes.registry import node_definitions_payload

router = APIRouter()


@router.get("/definitions", response_model=list[ManagedPipelineDefinitionRead])
def list_definitions(
    project_id: uuid.UUID = Query(...),
    include_archived: bool = Query(default=False),
    workspace_kind: str | None = Query(default=None),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> list[ManagedPipelineDefinitionRead]:
    """List managed pipeline definitions for one project."""

    if workspace_kind is not None and workspace_kind != "workflow_automation":
        raise HTTPException(
            status_code=422,
            detail="workspace_kind must be workflow_automation",
        )

    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="pipeline.read")
        definitions = list_pipeline_definitions(
            session,
            project=project,
            include_archived=include_archived,
        )
        definitions = _filter_definition_audience(session, project, definitions, user)
        if workspace_kind is not None:
            definitions = [
                definition
                for definition in definitions
                if definition.workspace_kind == workspace_kind
            ]
        return [_definition_read(session, definition) for definition in definitions]


@router.get("/node-types", response_model=list[ManagedPipelineNodeTypeResponse])
def list_node_types(
    user: AuthUser = Depends(get_current_user),
) -> list[ManagedPipelineNodeTypeResponse]:
    """Return the canonical registry of pipeline node types.

    This is the contract the canvas, inspector, backend validator, and
    runtime all share. It is a static registry with no tenant or project
    data, so any signed-in caller may read it. Node creation should come from this endpoint
    rather than frontend-local connector/transform conventions.
    """

    del user
    return [
        ManagedPipelineNodeTypeResponse.model_validate(item) for item in node_definitions_payload()
    ]


@router.post(
    "/definitions",
    response_model=ManagedPipelineDefinitionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_definition(
    body: ManagedPipelineDefinitionCreate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineDefinitionRead:
    """Create a versioned managed pipeline definition."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user, capability="pipeline.read")
        try:
            definition = create_pipeline_definition(
                session,
                project=project,
                body=body,
                actor_id=actor_id,
                actor_is_administrator=_administers(user, project),
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(definition)
        return _definition_read(session, definition)


@router.post(
    "/connectors/{connector_id}/downstream-transforms",
    response_model=ManagedPipelineDefinitionRead,
)
def add_connector_downstream_transform(
    connector_id: uuid.UUID,
    body: ConnectorDownstreamTransformRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineDefinitionRead:
    """Run a transform after this connector's sync in the named pipeline.

    The pipeline must already exist; this route never creates one.
    """

    actor_id = parse_actor(user)
    with get_session() as session:
        connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail="connector not found")
        project, _definition = _load_definition_project(session, body.definition_id, user)
        if project.id != connector.project_id:
            raise HTTPException(status_code=404, detail="connector not found")
        try:
            definition = add_downstream_transform_to_connector_pipeline(
                session,
                project=project,
                connector_id=connector_id,
                transform_id=body.transform_id,
                definition_id=body.definition_id,
                published_only=body.published_only,
                operation_config_overrides=body.operation_config_overrides,
                actor_id=actor_id,
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(definition)
        return _definition_read(session, definition)


@router.get("/definitions/{definition_id}", response_model=ManagedPipelineDefinitionRead)
def get_definition(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineDefinitionRead:
    """Read one managed pipeline definition."""

    with get_session() as session:
        _project, definition = _load_definition_project(session, definition_id, user)
        return _definition_read(session, definition)


@router.get(
    "/definitions/{definition_id}/output-destination", response_model=PipelineOutputDestination
)
def get_definition_output_destination(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> PipelineOutputDestination:
    """Where this pipeline's outputs land, so settings show the default instead of hiding it."""

    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        chosen = definition.output_folder_id
        usable = chosen is not None and usable_output_folder(
            session.get(AssetFolder, chosen), project.id
        )
        return PipelineOutputDestination(
            output_folder_id=chosen,
            folder_id=chosen
            if usable
            else automation_folder(session, project.id, "workflow_automation", definition.id),
            follows_pipeline=not usable,
            chosen_unavailable=chosen is not None and not usable,
            steps=[
                StepOutputDestination(
                    node_key=node_key,
                    output_folder_id=step.chosen_folder_id,
                    folder_id=step.folder_id,
                    folder_name=step.folder_name,
                    inherited=step.inherited,
                    chosen_unavailable=step.chosen_folder_id is not None and step.inherited,
                )
                for node_key, step in step_destinations(session, project.id, definition.id)
            ],
        )


@router.patch("/definitions/{definition_id}", response_model=ManagedPipelineDefinitionRead)
def patch_definition(
    definition_id: uuid.UUID,
    body: ManagedPipelineDefinitionUpdate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineDefinitionRead:
    """Update a definition and write a new immutable definition-version snapshot."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, _definition = _load_definition_project(session, definition_id, user)
        try:
            updated = update_pipeline_definition(
                session,
                project=project,
                definition_id=definition_id,
                body=body,
                actor_id=actor_id,
                actor_is_administrator=_administers(user, project),
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(updated)
        return _definition_read(session, updated)


@router.post("/definitions/{definition_id}/pause", response_model=ManagedPipelineDefinitionRead)
def pause_definition(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineDefinitionRead:
    """Stop this automation's automatic triggers. Manual runs still work."""

    return _set_triggers_enabled(definition_id, user, enabled=False)


@router.post("/definitions/{definition_id}/resume", response_model=ManagedPipelineDefinitionRead)
def resume_definition(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineDefinitionRead:
    """Let this automation's automatic triggers fire again."""

    return _set_triggers_enabled(definition_id, user, enabled=True)


def _set_triggers_enabled(
    definition_id: uuid.UUID,
    user: AuthUser,
    *,
    enabled: bool,
) -> ManagedPipelineDefinitionRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        project, _definition = _load_definition_project(session, definition_id, user)
        try:
            updated = set_pipeline_triggers_enabled(
                session,
                project=project,
                definition_id=definition_id,
                actor_id=actor_id,
                enabled=enabled,
            )
        except (ManagedPipelineConflictError, ManagedPipelineNotFoundError) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(updated)
        return _definition_read(session, updated)


@router.delete("/definitions/{definition_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_definition(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> None:
    """Archive a managed pipeline definition.

    The row is not hard-deleted because run records and definition
    versions must remain reviewable.
    """

    actor_id = parse_actor(user)
    with get_session() as session:
        project, _definition = _load_definition_project(session, definition_id, user)
        try:
            archive_pipeline_definition(
                session,
                project=project,
                definition_id=definition_id,
                actor_id=actor_id,
                archived_at=datetime.now(timezone.utc),
            )
        except ManagedPipelineNotFoundError as exc:
            raise _to_http_error(exc) from exc
        _close_workflow_automation_workspace_refs(session, definition_id)
        session.commit()


def _close_workflow_automation_workspace_refs(
    session: Session,
    definition_id: uuid.UUID,
) -> None:
    """Close open workflow-automation tabs/snapshots pointing at an archived definition.

    Archiving only soft-deletes the managed pipeline definition row. The
    conversation workspace tabs that reference it stay open, so the agent keeps
    treating the archived automation as the active workspace and operates on a
    deleted automation. Close those tabs, clear any ``active_tab_id`` that
    points at them, and drop the workspace snapshots so the automation cannot
    be resurrected in a research chat.
    """
    open_tabs = list(
        session.exec(
            select(ConversationWorkspaceTab).where(
                ConversationWorkspaceTab.workspace_kind == "workflow_automation",
                ConversationWorkspaceTab.workspace_id == definition_id,
                col(ConversationWorkspaceTab.closed_at).is_(None),
            )
        ).all()
    )
    if not open_tabs:
        return
    closed_at = datetime.now(timezone.utc)
    tab_ids = [tab.id for tab in open_tabs]
    for tab in open_tabs:
        tab.closed_at = closed_at
        session.add(tab)
    for conv in session.exec(
        select(Conversation).where(col(Conversation.active_tab_id).in_(tab_ids))
    ).all():
        conv.active_tab_id = None
        session.add(conv)
    session.exec(  # type: ignore[call-overload]
        delete(WorkspaceSnapshot).where(
            col(WorkspaceSnapshot.workspace_kind) == "workflow_automation",
            col(WorkspaceSnapshot.workspace_id) == definition_id,
        )
    )


@router.get(
    "/definitions/{definition_id}/versions",
    response_model=list[ManagedPipelineDefinitionVersionRead],
)
def list_definition_versions(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> list[ManagedPipelineDefinitionVersionRead]:
    """List immutable snapshots for a managed pipeline definition."""

    with get_session() as session:
        _project, definition = _load_definition_project(session, definition_id, user)
        rows = session.exec(
            select(ManagedPipelineDefinitionVersion)
            .where(ManagedPipelineDefinitionVersion.definition_id == definition.id)
            .order_by(col(ManagedPipelineDefinitionVersion.version))
        ).all()
        return [ManagedPipelineDefinitionVersionRead.model_validate(row) for row in rows]


def _administers(user: AuthUser, project: Project) -> bool:
    """Tenant-administrator authority over ``project``, which may assign pipeline owners.

    ``verify_project_access`` has already confined the project's tenant to the caller.
    """
    return has_tenant_capability(user, "tenant.administer", tenant_id=project.tenant_id)
