"""Current pipeline state from the existing definitions and run ledger."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import branch_scope_clause, exact_branch_scope_clause
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineTrigger
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.activity.service import visible_asset_reference


@dataclass(frozen=True)
class PipelineHealthItem:
    id: uuid.UUID
    name: str
    triggers_enabled: bool
    latest_status: str | None
    latest_run_at: datetime | None
    last_success_at: datetime | None
    next_run_at: datetime | None


def pipeline_health(session: Session, project: Project) -> list[PipelineHealthItem]:
    run = ManagedPipelineRun
    definition = ManagedPipelineDefinition
    run_scope = (
        col(run.definition_id) == col(definition.id),
        col(run.project_id) == project.id,
        col(run.tenant_id) == project.tenant_id,
        exact_branch_scope_clause(run),
    )
    latest_status = (
        sa.select(col(run.status))
        .where(*run_scope)
        .order_by(col(run.created_at).desc(), col(run.id).desc())
        .limit(1)
        .scalar_subquery()
    )
    latest_at = sa.select(sa.func.max(col(run.created_at))).where(*run_scope).scalar_subquery()
    last_success = (
        sa.select(sa.func.max(col(run.completed_at)))
        .where(*run_scope, col(run.status) == "succeeded")
        .scalar_subquery()
    )
    next_run = (
        sa.select(sa.func.min(col(ManagedPipelineTrigger.next_fire_at)))
        .where(
            col(ManagedPipelineTrigger.definition_id) == col(definition.id),
            col(ManagedPipelineTrigger.enabled).is_(True),
            branch_scope_clause(ManagedPipelineTrigger),
        )
        .scalar_subquery()
    )
    statement = (
        sa.select(
            col(definition.id),
            col(definition.name),
            col(definition.triggers_enabled),
            latest_status,
            latest_at,
            last_success,
            next_run,
        )
        .where(
            col(definition.project_id) == project.id,
            col(definition.tenant_id) == project.tenant_id,
            col(definition.archived_at).is_(None),
            branch_scope_clause(definition),
            visible_asset_reference(sa.literal("workflow_automation"), col(definition.id)),
        )
        .order_by(col(definition.name), col(definition.id))
    )
    return [PipelineHealthItem(*row) for row in session.execute(statement).all()]
