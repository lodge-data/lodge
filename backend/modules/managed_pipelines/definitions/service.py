"""Managed-pipeline definition CRUD service."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineNode,
    ManagedPipelineNodeSpec,
)
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.branching import (
    definition_visible,
    ensure_branch_owned,
    record_definition_change,
)
from backend.modules.managed_pipelines.definitions.connection_access import (
    require_owner_can_use_connections,
    require_personal_logins_changed_by_owner,
)
from backend.modules.managed_pipelines.definitions.edit_access import (
    require_definition_editable,
)
from backend.modules.managed_pipelines.definitions.output_folder import (
    check_output_folder,
    check_step_output_folders,
)
from backend.modules.managed_pipelines.definitions.ownership import (
    creation_owner,
    owner_after_edit,
)
from backend.modules.managed_pipelines.definitions.state import (
    definition_nodes,
    definition_to_parts,
    definition_triggers,
    rows_to_node_specs,
    rows_to_trigger_specs,
    write_version,
)
from backend.modules.managed_pipelines.definitions.triggers import (
    _create_trigger_rows,
    _sync_trigger_rows,
    _with_default_trigger,
    scope_legacy_schedules,
)
from backend.modules.managed_pipelines.definitions.triggers import (
    _initial_next_fire_at as _initial_next_fire_at,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
)
from backend.modules.managed_pipelines.validation.refs import tenant_matches
from backend.modules.managed_pipelines.validation.service import (
    normalize_draft_node_specs,
    validate_pipeline_graph,
)


def create_pipeline_definition(
    session: Session,
    *,
    project: Project,
    body: ManagedPipelineDefinitionCreate,
    actor_id: Optional[uuid.UUID],
    definition_id: uuid.UUID | None = None,
    actor_is_administrator: bool = False,
) -> ManagedPipelineDefinition:
    """Create a definition owned by its creator.

    ``actor_is_administrator`` is the caller's tenant-administrator authority
    over ``project``; only then may ``body.owner_id`` name somebody else.
    """
    _ensure_unique_name(session, project=project, name=body.name)
    owner_id = creation_owner(
        session,
        project,
        requested_owner_id=body.owner_id,
        actor_id=actor_id,
        actor_is_administrator=actor_is_administrator,
    )
    nodes_spec = normalize_draft_node_specs(body.nodes)
    triggers_spec = scope_legacy_schedules(_with_default_trigger(body.triggers), nodes_spec)
    validate_pipeline_graph(session, project=project, nodes=nodes_spec, triggers=triggers_spec)
    require_owner_can_use_connections(session, project=project, nodes=nodes_spec, owner_id=owner_id)
    require_personal_logins_changed_by_owner(
        session, project=project, nodes=nodes_spec, changed_by=actor_id
    )
    check_output_folder(session, project, body.output_folder_id)
    check_step_output_folders(session, project, nodes_spec)

    definition = ManagedPipelineDefinition(
        id=definition_id or uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=current_project_branch_id(),
        name=body.name,
        description=body.description,
        triggers_enabled=body.triggers_enabled,
        workspace_kind=body.workspace_kind,
        owner_id=owner_id,
        output_folder_id=body.output_folder_id,
        active_version=1,
        retry_policy=body.retry_policy,
        freshness_policy=body.freshness_policy,
        test_scenarios=body.test_scenarios,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(definition)
    _flush_named_definition(session)
    nodes = _create_node_rows(session, definition=definition, nodes=nodes_spec)
    triggers = _create_trigger_rows(session, definition=definition, triggers=triggers_spec)
    write_version(
        session,
        definition=definition,
        nodes=nodes,
        triggers=triggers,
        actor_id=actor_id,
        change_reason="create",
    )
    session.flush()
    record_definition_change(session, definition, actor_id=actor_id)
    return definition


def get_pipeline_definition(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
) -> ManagedPipelineDefinition:
    scope = current_project_branch_id()
    if scope is not None:
        working_change = session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == scope)
            .where(ProjectBranchChange.resource_kind == "workflow_automation")
            .where(ProjectBranchChange.logical_resource_id == definition_id)
            .execution_options(include_all_project_branches=True)
        ).first()
        if working_change is not None:
            working_copy = session.exec(
                select(ManagedPipelineDefinition)
                .where(ManagedPipelineDefinition.id == working_change.resource_id)
                .where(ManagedPipelineDefinition.project_branch_id == scope)
                .execution_options(include_all_project_branches=True)
            ).first()
            if working_copy is not None:
                return _definition_in_scope(working_copy, project)
    definition = _definition_in_scope(
        visible_scoped_row_or_none(session, ManagedPipelineDefinition, definition_id),
        project,
    )
    if not definition_visible(definition):
        raise ManagedPipelineNotFoundError("pipeline definition not found")
    return definition


def list_pipeline_definitions(
    session: Session,
    *,
    project: Project,
    include_archived: bool = False,
    where: Any = None,
) -> list[ManagedPipelineDefinition]:
    """``where`` narrows the definitions in SQL, such as to those syncing a connection."""
    stmt = (
        select(ManagedPipelineDefinition)
        .where(ManagedPipelineDefinition.project_id == project.id)
        .where(ManagedPipelineDefinition.tenant_id == project.tenant_id)
        .where(branch_scope_clause(ManagedPipelineDefinition))
        .order_by(col(ManagedPipelineDefinition.updated_at).desc())
    )
    if where is not None:
        stmt = stmt.where(where)
    if not include_archived:
        stmt = stmt.where(col(ManagedPipelineDefinition.archived_at).is_(None))
    definitions = list(session.exec(stmt).all())
    scope = current_project_branch_id()
    if scope is None:
        return definitions
    replaced_main_ids = set(
        session.exec(
            select(ProjectBranchChange.logical_resource_id)
            .where(ProjectBranchChange.branch_id == scope)
            .where(ProjectBranchChange.resource_kind == "workflow_automation")
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    return [
        definition
        for definition in definitions
        if not is_main_owned(definition) or definition.id not in replaced_main_ids
    ]


# A connection acts for a person (or app, guest, service account) when an
# access principal is stamped on it; otherwise it is the platform itself, such
# as the scheduler, and item editor restrictions do not apply. This mirrors
# lodge_has_access_principal(), which the runtime role cannot call directly.
def update_pipeline_definition(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    body: ManagedPipelineDefinitionUpdate,
    actor_id: Optional[uuid.UUID],
    actor_is_administrator: bool = False,
) -> ManagedPipelineDefinition:
    """Write a new definition version.

    A behaviour change by somebody other than the owner makes them the owner
    (see ``definitions.ownership``); ``actor_is_administrator`` lets a tenant
    administrator name a different owner instead.
    """
    definition = get_pipeline_definition(session, project=project, definition_id=definition_id)
    require_definition_editable(session, definition)
    definition = ensure_branch_owned(session, definition, actor_id=actor_id)
    if definition.archived_at is not None:
        raise ManagedPipelineConflictError("cannot update an archived pipeline definition")

    values = body.model_dump(exclude_unset=True)
    if not values:
        return definition

    if "name" in values:
        _ensure_unique_name(
            session,
            project=project,
            name=values["name"],
            exclude_id=definition.id,
        )
    owner_id = owner_after_edit(
        session,
        project,
        definition,
        changed_fields=values.keys(),
        requested_owner_id=values.get("owner_id"),
        owner_requested="owner_id" in values,
        actor_id=actor_id,
        actor_is_administrator=actor_is_administrator,
    )
    nodes_spec = body.nodes if "nodes" in body.model_fields_set else None
    triggers_spec = (
        _with_default_trigger(body.triggers or []) if "triggers" in body.model_fields_set else None
    )
    if nodes_spec is not None:
        nodes_spec = normalize_draft_node_specs(nodes_spec)
    if triggers_spec is not None:
        triggers_spec = scope_legacy_schedules(
            triggers_spec,
            nodes_spec
            if nodes_spec is not None
            else rows_to_node_specs(definition_nodes(session, definition.id)),
        )
    if nodes_spec is not None or triggers_spec is not None:
        validate_pipeline_graph(
            session,
            project=project,
            nodes=nodes_spec
            if nodes_spec is not None
            else rows_to_node_specs(definition_nodes(session, definition.id)),
            triggers=(
                triggers_spec
                if triggers_spec is not None
                else rows_to_trigger_specs(definition_triggers(session, definition.id))
            ),
        )

    if nodes_spec is not None or triggers_spec is not None or owner_id != definition.owner_id:
        saved_nodes = (
            nodes_spec
            if nodes_spec is not None
            else rows_to_node_specs(definition_nodes(session, definition.id))
        )
        require_owner_can_use_connections(
            session, project=project, nodes=saved_nodes, owner_id=owner_id
        )
        require_personal_logins_changed_by_owner(
            session, project=project, nodes=saved_nodes, changed_by=actor_id
        )

    check_output_folder(session, project, values.get("output_folder_id"))
    if nodes_spec is not None:
        check_step_output_folders(
            session, project, nodes_spec, saved=definition_nodes(session, definition.id)
        )
    for field in (
        "name",
        "description",
        "workspace_kind",
        "output_folder_id",
        "retry_policy",
        "freshness_policy",
        "test_scenarios",
    ):
        if field in values:
            setattr(definition, field, values[field])
    definition.owner_id = owner_id
    definition.updated_by = actor_id
    definition.active_version += 1
    session.add(definition)
    if "name" in values:
        _flush_named_definition(session)

    if nodes_spec is not None:
        for node_row in definition_nodes(session, definition.id):
            session.delete(node_row)
        session.flush()
        nodes = _create_node_rows(session, definition=definition, nodes=nodes_spec)
    else:
        nodes = definition_nodes(session, definition.id)

    if triggers_spec is not None:
        triggers = _sync_trigger_rows(
            session,
            definition=definition,
            triggers=triggers_spec,
        )
    else:
        triggers = definition_triggers(session, definition.id)

    write_version(
        session,
        definition=definition,
        nodes=nodes,
        triggers=triggers,
        actor_id=actor_id,
        change_reason="update",
    )
    session.flush()
    record_definition_change(
        session,
        definition,
        actor_id=actor_id,
        change_type="updated",
    )
    return definition


def set_pipeline_triggers_enabled(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    actor_id: Optional[uuid.UUID],
    enabled: bool,
) -> ManagedPipelineDefinition:
    """Turn automatic triggers on or off for one automation.

    This is the whole of the automation on/off switch. It does not gate manual
    runs, and there is no separate review or activation step: work is isolated
    on a project branch and merging to Main is the operator's sign-off.
    """
    definition = get_pipeline_definition(session, project=project, definition_id=definition_id)
    require_definition_editable(session, definition)
    definition = ensure_branch_owned(session, definition, actor_id=actor_id)
    if definition.archived_at is not None:
        raise ManagedPipelineConflictError(
            "cannot change trigger state on an archived pipeline definition"
        )
    if enabled:
        require_personal_logins_changed_by_owner(
            session,
            project=project,
            nodes=rows_to_node_specs(definition_nodes(session, definition.id)),
            changed_by=actor_id,
        )
    definition.triggers_enabled = enabled
    definition.updated_by = actor_id
    session.add(definition)
    session.flush()
    record_definition_change(
        session,
        definition,
        actor_id=actor_id,
        change_type="updated",
    )
    return definition


def archive_pipeline_definition(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    actor_id: Optional[uuid.UUID],
    archived_at: datetime,
) -> ManagedPipelineDefinition:
    definition = get_pipeline_definition(session, project=project, definition_id=definition_id)
    require_definition_editable(session, definition)
    definition = ensure_branch_owned(session, definition, actor_id=actor_id)
    if definition.archived_at is None:
        definition.archived_at = archived_at
        definition.updated_by = actor_id
        session.add(definition)
        session.flush()
        record_definition_change(
            session,
            definition,
            actor_id=actor_id,
            change_type="updated",
        )
    return definition


def _ensure_unique_name(
    session: Session,
    *,
    project: Project,
    name: str,
    exclude_id: Optional[uuid.UUID] = None,
) -> None:
    stmt = (
        select(ManagedPipelineDefinition)
        .where(ManagedPipelineDefinition.project_id == project.id)
        .where(ManagedPipelineDefinition.tenant_id == project.tenant_id)
        .where(ManagedPipelineDefinition.name == name)
        .where(col(ManagedPipelineDefinition.archived_at).is_(None))
        .where(branch_scope_clause(ManagedPipelineDefinition))
    )
    if exclude_id is not None:
        stmt = stmt.where(ManagedPipelineDefinition.id != exclude_id)
    existing = session.exec(stmt).first()
    if existing is not None:
        raise ManagedPipelineConflictError(_NAME_TAKEN)


_NAME_TAKEN = "pipeline name already exists in this project"
_ACTIVE_NAME_INDEX = "uq_managed_pipeline_definition_project_name_active"


def _flush_named_definition(session: Session) -> None:
    """Write a new or renamed definition, reporting a name clash as a conflict.

    ``_ensure_unique_name`` only sees pipelines the caller may read. One the
    caller cannot see still holds its name in the unique index, and that clash
    surfaces here. The failed flush leaves the transaction unusable, so the
    caller's request ends with this conflict and rolls back.
    """
    try:
        session.flush()
    except IntegrityError as exc:
        diag = getattr(getattr(exc, "orig", None), "diag", None)
        if getattr(diag, "constraint_name", None) == _ACTIVE_NAME_INDEX:
            raise ManagedPipelineConflictError(_NAME_TAKEN) from exc
        raise


def _create_node_rows(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    nodes: Sequence[ManagedPipelineNodeSpec],
) -> list[ManagedPipelineNode]:
    rows: list[ManagedPipelineNode] = []
    for node in nodes:
        row = ManagedPipelineNode(
            tenant_id=definition.tenant_id,
            definition_id=definition.id,
            project_id=definition.project_id,
            node_key=node.node_key,
            node_type=node.node_type,
            display_name=node.display_name or node.node_key,
            config=node.config,
            dependencies=[dep.model_dump() for dep in node.dependencies],
            position=node.position,
            enabled=node.enabled,
        )
        session.add(row)
        rows.append(row)
    session.flush()
    return rows


def _definition_in_scope(
    definition: Optional[ManagedPipelineDefinition],
    project: Project,
) -> ManagedPipelineDefinition:
    if (
        definition is None
        or definition.project_id != project.id
        or not tenant_matches(definition.tenant_id, project)
    ):
        raise ManagedPipelineNotFoundError("pipeline definition not found")
    return definition


__all__ = [
    "archive_pipeline_definition",
    "create_pipeline_definition",
    "definition_to_parts",
    "get_pipeline_definition",
    "list_pipeline_definitions",
    "set_pipeline_triggers_enabled",
    "update_pipeline_definition",
]
