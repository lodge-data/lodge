"""Project-branch policy for managed pipeline definitions."""

from __future__ import annotations

import copy
import uuid
from typing import Optional

from sqlmodel import Session, select

from backend.core.ontology.branch_fingerprint import fork_point_details
from backend.core.ontology.branch_scope import current_project_branch_id, scoped_row_visible
from backend.core.ontology.branch_visibility import is_main_owned, main_owned_clause
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.models.project_branches import ProjectBranchChange


def definition_visible(definition: ManagedPipelineDefinition) -> bool:
    return scoped_row_visible(definition)


def ensure_branch_owned(
    session: Session,
    definition: ManagedPipelineDefinition,
    *,
    actor_id: Optional[uuid.UUID],
) -> ManagedPipelineDefinition:
    """Return the branch working copy, cloning the complete graph on first edit."""

    scope = current_project_branch_id()
    if scope is None or definition.project_branch_id == scope:
        return definition
    if not is_main_owned(definition):
        raise ValueError("pipeline belongs to another project branch")

    existing_change = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == scope)
        .where(ProjectBranchChange.resource_kind == "workflow_automation")
        .where(ProjectBranchChange.logical_resource_id == definition.id)
        .execution_options(include_all_project_branches=True)
    ).first()
    if existing_change is not None:
        existing = session.exec(
            select(ManagedPipelineDefinition)
            .where(ManagedPipelineDefinition.id == existing_change.resource_id)
            .where(ManagedPipelineDefinition.project_branch_id == scope)
            .execution_options(include_all_project_branches=True)
        ).first()
        if existing is not None:
            return existing

    clone = _copy_row(
        definition,
        project_branch_id=scope,
        updated_by=actor_id,
    )
    session.add(clone)
    session.flush()
    for model in (
        ManagedPipelineNode,
        ManagedPipelineTrigger,
        ManagedPipelineDefinitionVersion,
    ):
        rows = session.exec(
            select(model)
            .where(model.definition_id == definition.id)
            .where(main_owned_clause(model))
            .execution_options(include_all_project_branches=True)
        ).all()
        for row in rows:
            session.add(
                _copy_row(
                    row,
                    definition_id=clone.id,
                    project_branch_id=scope,
                )
            )
    session.flush()
    from backend.modules.project_branches.branches import record_branch_change

    record_branch_change(
        session,
        project_id=clone.project_id,
        tenant_id=clone.tenant_id,
        resource_kind="workflow_automation",
        resource_id=clone.id,
        logical_resource_id=definition.id,
        display_name=clone.name,
        change_type="updated",
        details={
            "active_version": clone.active_version,
            **fork_point_details(definition),
        },
        actor_id=actor_id,
    )
    return clone


def _copy_row(row, **overrides):
    values = {
        column.key: copy.deepcopy(getattr(row, column.key))
        for column in row.__table__.columns
        if column.key not in {"id", "created_at", "updated_at"}
    }
    values.update(overrides)
    return type(row)(**values)


def record_definition_change(
    session: Session,
    definition: ManagedPipelineDefinition,
    *,
    actor_id: Optional[uuid.UUID],
    change_type: str = "created",
) -> None:
    if current_project_branch_id() is None:
        return
    from backend.modules.project_branches.branches import record_branch_change

    existing = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == current_project_branch_id())
        .where(ProjectBranchChange.resource_kind == "workflow_automation")
        .where(ProjectBranchChange.resource_id == definition.id)
        .execution_options(include_all_project_branches=True)
    ).first()

    record_branch_change(
        session,
        project_id=definition.project_id,
        tenant_id=definition.tenant_id,
        resource_kind="workflow_automation",
        resource_id=definition.id,
        logical_resource_id=(existing.logical_resource_id if existing is not None else None),
        display_name=definition.name,
        change_type=change_type,
        details={
            **(existing.details if existing is not None else {}),
            "active_version": definition.active_version,
        },
        actor_id=actor_id,
    )


__all__ = [
    "definition_visible",
    "ensure_branch_owned",
    "record_definition_change",
]
