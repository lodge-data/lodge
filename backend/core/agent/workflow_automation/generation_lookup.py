"""Name-lookup helpers for workflow generation."""

from __future__ import annotations

from sqlmodel import col, select

from backend.core.agent.workflow_automation.scope import WORKFLOW_AUTOMATION_KIND
from backend.models.projects.projects import Project


def _existing_workflow_by_name(session, *, project: Project, name: str):
    from backend.models.pipelines.definitions import ManagedPipelineDefinition

    return session.exec(
        select(ManagedPipelineDefinition)
        .where(ManagedPipelineDefinition.project_id == project.id)
        .where(ManagedPipelineDefinition.tenant_id == project.tenant_id)
        .where(ManagedPipelineDefinition.workspace_kind == WORKFLOW_AUTOMATION_KIND)
        .where(ManagedPipelineDefinition.name == name)
        .where(col(ManagedPipelineDefinition.archived_at).is_(None))
    ).first()


def _unique_workflow_name(session, *, project: Project, name: str) -> str:
    """Return a non-conflicting workflow name for fresh generation requests."""

    if _existing_workflow_by_name(session, project=project, name=name) is None:
        return name
    for suffix in range(2, 1000):
        candidate = f"{name} ({suffix})"
        if _existing_workflow_by_name(session, project=project, name=candidate) is None:
            return candidate
    raise ValueError(f"Could not find an available workflow name for {name!r}")
