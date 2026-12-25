"""Who may change a pipeline when its item sharing names editors."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineDefinition
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineEditorRequiredError,
)

_ACTS_FOR_PRINCIPAL = (
    "coalesce(current_setting('lodge.principal_kind', true) "
    "IN ('user','service_account','public_app','guest'), false) "
    "AND NULLIF(btrim(current_setting('lodge.principal_id', true)), '') IS NOT NULL"
)


def definition_edit_denied(session: Session, definition: ManagedPipelineDefinition) -> bool:
    """Whether the pipeline's editor restriction excludes the caller.

    Item sharing can name the people who may change a pipeline while everyone
    else keeps running it. The platform's own connections are never excluded.
    """
    return bool(
        session.scalar(
            text(
                f"SELECT {_ACTS_FOR_PRINCIPAL} AND EXISTS("
                "SELECT 1 FROM lodge_denied_access_operations(:project,'workflow_automation',"
                "ARRAY[CAST(:definition AS uuid)],'write') WHERE property_name='')"
            ),
            {"project": definition.project_id, "definition": definition.id},
        )
    )


def require_definition_editable(session: Session, definition: ManagedPipelineDefinition) -> None:
    """Refuse a change by someone the pipeline's editor restriction excludes."""
    if definition_edit_denied(session, definition):
        raise ManagedPipelineEditorRequiredError(
            "Only this pipeline's editors can change it. Ask one of them, "
            "or copy the pipeline and change your copy."
        )


def require_function_editable(
    session: Session, *, project_id: uuid.UUID, function_id: uuid.UUID
) -> None:
    """Refuse a function edit that would change a pipeline the caller cannot edit.

    A function's source is part of every pipeline that runs it, so a pipeline
    editor restriction covers the functions its nodes call. The database
    checks every pipeline, including ones the caller cannot see, and reports
    only whether one blocks the edit.
    """
    if session.scalar(
        text(f"SELECT {_ACTS_FOR_PRINCIPAL} AND lodge_function_edit_blocked(:project, :function)"),
        {"project": project_id, "function": function_id},
    ):
        raise ManagedPipelineConflictError(
            "This function runs in a pipeline that only its editors can change"
        )
