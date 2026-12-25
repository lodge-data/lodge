"""Default workspace factories for agent-openable workspace kinds."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from backend.core.agent.workspace_capabilities.contracts import WorkspaceFactory

logger = logging.getLogger(__name__)

# Each lazy-imports its model so the capability module stays light —
# importing all 6 models eagerly would be a ~30-table import graph
# the prompt-build hot path doesn't need.
#
# Transform is intentionally absent: a transform without a target
# data_source binding is a no-op artifact, so the agent must always
# pass an existing ``workspace_id`` for transforms (or use the
# transform creation flow before opening it as a tab).


def _make_default_factory(
    *,
    model_path: str,
    name_field: str,
    default_label: str,
    extra_fields: Optional[dict[str, Any]] = None,
) -> WorkspaceFactory:
    """Build a ``create_default_workspace`` factory for a kind.

    Each kind only differs in (a) which model class to instantiate,
    (b) whether the name column is called ``name`` or ``title``, and
    (c) any non-null model columns without a default that a blank row
    must still set (``extra_fields`` — e.g. a network workspace's
    ``source_type`` discriminator). Lazy-importing on first call (rather
    than at module-import time) keeps the agent's prompt-build hot path
    off the 30-table model dependency graph.
    """

    def factory(
        session,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        label: Optional[str] = None,
    ) -> uuid.UUID:
        from backend.models.projects.projects import get_project_tenant_id

        module_name, class_name = model_path.rsplit(".", 1)
        module = __import__(module_name, fromlist=[class_name])
        model_class = getattr(module, class_name)
        kwargs: dict[str, Any] = {
            "id": uuid.uuid4(),
            "project_id": project_id,
            "tenant_id": get_project_tenant_id(session, project_id),
            name_field: label or default_label,
            **(extra_fields or {}),
        }
        ws = model_class(**kwargs)
        session.add(ws)
        session.flush()
        return ws.id

    return factory


_create_default_network = _make_default_factory(
    model_path="backend.models.workspaces.network.NetworkWorkspace",
    name_field="name",
    default_label="Untitled Network",
    # A blank network workspace visualizes the project entity graph; the
    # "mapping" source needs a mapping_id, "entities" does not.
    extra_fields={"source_type": "entities"},
)


def _create_default_document_workspace(
    session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    label: Optional[str] = None,
) -> uuid.UUID:
    from backend.core.wopi.seed import seed_initial_docx
    from backend.models.documents.workspaces import DocumentWorkspace
    from backend.models.projects.projects import get_project_tenant_id

    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=get_project_tenant_id(session, project_id),
        name=label or "Untitled Document",
        content_format="docx",
        materialized_text="",
        legacy_blocknote_json={},
        settings_json={},
        created_by=user_id,
    )
    session.add(workspace)
    session.flush()
    seed_initial_docx(
        session,
        workspace,
        source_doc=None,
        seed_markdown="",
        actor_id=user_id,
        label="initial",
    )
    return workspace.id


_create_default_spreadsheet = _make_default_factory(
    model_path="backend.models.tables.spreadsheets.SpreadsheetWorkspace",
    name_field="name",
    default_label="Untitled Spreadsheet",
)


def _create_default_app_workspace(
    session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    label: Optional[str] = None,
) -> uuid.UUID:
    from backend.models.projects.projects import get_project_tenant_id
    from backend.modules.app_workspaces.service import create_app_workspace

    workspace = create_app_workspace(
        session,
        project_id=project_id,
        tenant_id=get_project_tenant_id(session, project_id),
        actor_id=user_id,
        name=label or "Untitled App",
    )
    return workspace.id


def _create_default_workflow_automation(
    session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    label: Optional[str] = None,
) -> uuid.UUID:
    from backend.models.pipelines.enums import ManagedPipelineTriggerType
    from backend.models.pipelines.schemas import (
        ManagedPipelineDefinitionCreate,
        ManagedPipelineTriggerSpec,
    )
    from backend.models.projects.projects import Project
    from backend.modules.managed_pipelines import (
        ManagedPipelineConflictError,
        create_pipeline_definition,
    )
    from backend.modules.managed_pipelines.definitions.service import list_pipeline_definitions

    project = session.get(Project, project_id)
    if project is None:
        raise ValueError("Project not found")
    name = label or "Untitled Pipeline"
    try:
        definition = create_pipeline_definition(
            session,
            project=project,
            body=ManagedPipelineDefinitionCreate(
                project_id=project.id,
                name=name,
                workspace_kind="workflow_automation",
                nodes=[],
                triggers=[
                    ManagedPipelineTriggerSpec(
                        trigger_key="manual",
                        trigger_type=ManagedPipelineTriggerType.MANUAL.value,
                        display_name="Manual run",
                        config={},
                        enabled=True,
                    )
                ],
            ),
            actor_id=user_id,
        )
    except ManagedPipelineConflictError:
        existing = next(
            (
                candidate
                for candidate in list_pipeline_definitions(
                    session,
                    project=project,
                )
                if candidate.workspace_kind == "workflow_automation" and candidate.name == name
            ),
            None,
        )
        if existing is None:
            raise
        definition = existing
    return definition.id


__all__ = [
    "_create_default_document_workspace",
    "_create_default_app_workspace",
    "_create_default_network",
    "_create_default_spreadsheet",
    "_create_default_workflow_automation",
    "_make_default_factory",
]
