"""Project, record and input boundaries for explicitly admitted app triggers."""

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import ColumnElement, and_
from sqlmodel import Session, col

from backend.api.deps import (
    ProjectPolicyOperation,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.files.access import readable_file_or_404
from backend.api.modeling.run_input_access import authorize_video
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.record_admission import visible_ids


def _app_definition(
    session: Session,
    project_id: uuid.UUID,
    definition_id: uuid.UUID,
    *,
    allow_archived: bool = False,
):
    definition = visible_scoped_row_or_none(session, ManagedPipelineDefinition, definition_id)
    if (
        definition is None
        or definition.project_id != project_id
        or (definition.archived_at is not None and not allow_archived)
        or definition.id
        not in visible_ids(session, project_id, AssetKind.WORKFLOW_AUTOMATION, [definition.id])
    ):
        raise HTTPException(404, "Pipeline not found")
    return definition


def allows_app_runs(trigger: ManagedPipelineTrigger) -> bool:
    """A webhook trigger its author explicitly opened to embedded apps."""
    return trigger.trigger_type == "webhook" and trigger.config.get("allow_app_runs") is True


def app_trigger_clause() -> ColumnElement[bool]:
    """``allows_app_runs`` as a SQL condition on ``ManagedPipelineTrigger``."""
    return and_(
        col(ManagedPipelineTrigger.trigger_type) == "webhook",
        ManagedPipelineTrigger.config["allow_app_runs"].as_boolean().is_(True),
    )


def _verify_app_run_read(session: Session, project_id: uuid.UUID, user: AuthUser) -> Project:
    """Who may read app runs at all: the run capability plus export-control metadata reads."""
    project = verify_project_access(session, project_id, user, capability="pipeline.run")
    verify_project_export_controls(
        session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
    )
    return project


def _owned_app_run(
    session: Session, project_id: uuid.UUID, run_id: uuid.UUID, user: AuthUser
) -> ManagedPipelineRun:
    _verify_app_run_read(session, project_id, user)
    run = visible_scoped_row_or_none(session, ManagedPipelineRun, run_id)
    if run is None or run.project_id != project_id or run.actor_id != parse_actor(user):
        raise HTTPException(404, "Pipeline run not found")
    _app_definition(session, project_id, run.definition_id, allow_archived=True)
    return run


def _verify_input_assets(
    session: Session, project_id: uuid.UUID, schema: dict[str, Any], payload: Any, user: AuthUser
) -> None:
    """A picker is an asset reference, including inside nested objects and lists."""
    picker = schema.get("x-lodge-picker")
    if picker is not None and payload is not None:
        try:
            kind = AssetKind(picker)
            identifier = uuid.UUID(str(payload))
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, "Invalid pipeline input asset") from exc
        if identifier not in visible_ids(session, project_id, kind, [identifier]):
            raise HTTPException(404, "Pipeline input asset not found")
        if kind == AssetKind.VIDEO:
            authorize_video(session, project_id=project_id, video_id=identifier, user=user)
        elif kind == AssetKind.FILE:
            readable_file_or_404(session, project_id, identifier, user)
    properties = schema.get("properties", {})
    if isinstance(payload, dict) and isinstance(properties, dict):
        for key, child in properties.items():
            if key in payload and isinstance(child, dict):
                _verify_input_assets(session, project_id, child, payload[key], user)
    items = schema.get("items")
    if isinstance(payload, list) and isinstance(items, dict):
        for value in payload:
            _verify_input_assets(session, project_id, items, value, user)
    for key in ("allOf", "anyOf", "oneOf"):
        for child in schema.get(key, []):
            if isinstance(child, dict):
                _verify_input_assets(session, project_id, child, payload, user)
