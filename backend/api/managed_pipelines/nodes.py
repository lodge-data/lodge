"""Pipeline node binding routes for managed-pipeline admin APIs."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.managed_pipelines.contracts import (
    PipelineNodeConnectorBindRequest,
    PipelineNodeConnectorCreateRequest,
    PipelineNodeConnectorResponse,
    PipelineNodeTransformBindRequest,
    PipelineNodeTransformCreateRequest,
    PipelineNodeTransformResponse,
)
from backend.api.managed_pipelines.helpers import (
    _definition_node_specs_with_config,
    _definition_read,
    _definition_trigger_specs,
    _load_definition_project,
    _to_http_error,
)
from backend.api.managed_pipelines.transform_helpers import (
    _copy_transform_for_pipeline_node,
    _ensure_transform_can_be_copied,
    _localize_foreign_transform_node_specs,
)
from backend.api.transforms import _validate_inputs_or_422, _validate_operation_or_422
from backend.core.auth.base import AuthUser
from backend.core.connectors.reads import connector_read
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionUpdate,
)
from backend.models.transforms import Transform, TransformRead
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.library.destinations import beside_pipeline
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.validation.connector_config import node_connector_settings
from backend.modules.versions import TransformSnapshotError, snapshot_transform

router = APIRouter()


@router.post(
    "/definitions/{definition_id}/nodes/{node_key}/connector",
    response_model=PipelineNodeConnectorResponse,
)
def create_connector_for_node(
    definition_id: uuid.UUID,
    node_key: str,
    body: PipelineNodeConnectorCreateRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> PipelineNodeConnectorResponse:
    """Create credentials/config and bind a connector node atomically."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        from backend.api.connectors.create import create_connector_in_session
        from backend.api.connectors.schemas import GenericConnectorCreate

        connector = create_connector_in_session(
            session,
            GenericConnectorCreate(project_id=project.id, **body.model_dump()),
            user,
        )
        nodes = _definition_node_specs_with_config(
            session,
            definition,
            node_key=node_key,
            expected_node_type="connector_sync",
            display_name=connector.display_name,
            config_updates={
                "connector_id": str(connector.id),
                "connector_type": connector.connector_type,
                "dispatch_mode": "pipeline",
                "connector_config": node_connector_settings(connector.connector_type, body.config),
            },
        )
        try:
            definition = update_pipeline_definition(
                session,
                project=project,
                definition_id=definition.id,
                body=ManagedPipelineDefinitionUpdate(
                    nodes=nodes,
                    triggers=_definition_trigger_specs(session, definition),
                ),
                actor_id=actor_id,
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineNotFoundError,
            ManagedPipelineValidationError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(connector)
        session.refresh(definition)
        return PipelineNodeConnectorResponse(
            definition=_definition_read(session, definition),
            connector=connector_read(session, connector),
        )


@router.post(
    "/definitions/{definition_id}/nodes/{node_key}/connector-binding",
    response_model=PipelineNodeConnectorResponse,
)
def bind_connector_to_node(
    definition_id: uuid.UUID,
    node_key: str,
    body: PipelineNodeConnectorBindRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> PipelineNodeConnectorResponse:
    """Attach an existing credential connection to a connector node."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        connector = visible_scoped_row_or_none(session, ConnectorConfig, body.connector_id)
        if (
            connector is None
            or connector.project_id != project.id
            or connector.tenant_id != project.tenant_id
        ):
            raise HTTPException(status_code=404, detail="Connector not found")
        node_config = node_connector_settings(
            connector.connector_type,
            body.connector_config if body.connector_config is not None else connector.config_json,
        )
        nodes = _definition_node_specs_with_config(
            session,
            definition,
            node_key=node_key,
            expected_node_type="connector_sync",
            display_name=connector.display_name,
            config_updates={
                "connector_id": str(connector.id),
                "connector_type": connector.connector_type,
                "dispatch_mode": "pipeline",
                "connector_config": node_config,
            },
        )
        try:
            definition = update_pipeline_definition(
                session,
                project=project,
                definition_id=definition.id,
                body=ManagedPipelineDefinitionUpdate(
                    nodes=nodes,
                    triggers=_definition_trigger_specs(session, definition),
                ),
                actor_id=actor_id,
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineNotFoundError,
            ManagedPipelineValidationError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(definition)
        return PipelineNodeConnectorResponse(
            definition=_definition_read(session, definition),
            connector=connector_read(session, connector),
        )


def _bind_transform_node(
    *,
    session,
    project,
    definition: ManagedPipelineDefinition,
    node_key: str,
    transform: Transform,
    operation_config_overrides: dict[str, Any],
    actor_id: uuid.UUID | None,
    user: AuthUser,
) -> ManagedPipelineDefinition:
    nodes = _definition_node_specs_with_config(
        session,
        definition,
        node_key=node_key,
        expected_node_type="transform_run",
        display_name=f"Run {transform.display_name}",
        config_updates={
            "transform_id": str(transform.id),
            "transform_kind": transform.kind,
            "operation_kind": transform.operation_kind,
            "published_only": False,
            "operation_config_overrides": operation_config_overrides,
        },
    )
    nodes = _localize_foreign_transform_node_specs(
        session,
        specs=nodes,
        target_project=project,
        user=user,
        actor_id=actor_id,
    )
    return update_pipeline_definition(
        session,
        project=project,
        definition_id=definition.id,
        body=ManagedPipelineDefinitionUpdate(
            nodes=nodes,
            triggers=_definition_trigger_specs(session, definition),
        ),
        actor_id=actor_id,
    )


@router.post(
    "/definitions/{definition_id}/nodes/{node_key}/transform",
    response_model=PipelineNodeTransformResponse,
)
def create_transform_for_node(
    definition_id: uuid.UUID,
    node_key: str,
    body: PipelineNodeTransformCreateRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> PipelineNodeTransformResponse:
    """Create a transform asset/workspace and bind its pipeline node atomically."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        # The transform is part of a shared pipeline, so it lands beside it.
        with beside_pipeline(session, project.id, definition.id):
            if body.transform.project_id != project.id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="transform.project_id must match the pipeline project",
                )
            existing = session.execute(
                select(Transform).where(
                    Transform.project_id == project.id,
                    Transform.display_name == body.transform.display_name,
                )
            ).first()
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"A transform named {body.transform.display_name!r} "
                        "already exists in this project."
                    ),
                )
            _validate_inputs_or_422(session, project_id=project.id, inputs=body.transform.inputs)
            operation_config = _validate_operation_or_422(
                transform_kind=body.transform.kind,
                operation_kind=body.transform.operation_kind,
                operation_config=body.transform.operation_config,
            )
            transform = Transform(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                project_id=project.id,
                display_name=body.transform.display_name,
                description=body.transform.description,
                kind=body.transform.kind,
                operation_kind=body.transform.operation_kind,
                operation_config=operation_config,
                source_code=body.transform.source_code,
                inputs=body.transform.inputs,
                schedule_cron=body.transform.schedule_cron,
                auto_rerun_on_upstream=body.transform.auto_rerun_on_upstream,
                created_by=actor_id,
            )
            session.add(transform)
            session.flush()
            try:
                snapshot_transform(session, transform.id, label="created", actor_id=actor_id)
            except TransformSnapshotError as exc:
                raise HTTPException(status_code=500, detail="snapshot failed") from exc
            publish_asset_created(
                session,
                asset_kind=AssetKind.TRANSFORM,
                asset_id=transform.id,
                project_id=transform.project_id,
                tenant_id=transform.tenant_id,
                actor_id=actor_id,
                payload={
                    "name": transform.display_name,
                    "kind": transform.kind,
                    "operation_kind": transform.operation_kind,
                },
            )
            try:
                definition = _bind_transform_node(
                    session=session,
                    project=project,
                    definition=definition,
                    node_key=node_key,
                    transform=transform,
                    operation_config_overrides=body.operation_config_overrides,
                    actor_id=actor_id,
                    user=user,
                )
            except (
                ManagedPipelineConflictError,
                ManagedPipelineNotFoundError,
                ManagedPipelineValidationError,
            ) as exc:
                raise _to_http_error(exc) from exc
            session.commit()
            session.refresh(transform)
            session.refresh(definition)
            return PipelineNodeTransformResponse(
                definition=_definition_read(session, definition),
                transform=TransformRead.model_validate(transform),
            )


@router.post(
    "/definitions/{definition_id}/nodes/{node_key}/transform-binding",
    response_model=PipelineNodeTransformResponse,
)
def bind_transform_to_node(
    definition_id: uuid.UUID,
    node_key: str,
    body: PipelineNodeTransformBindRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> PipelineNodeTransformResponse:
    """Copy an existing transform asset into a node-owned pipeline transform."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        transform = session.get(Transform, body.transform_id)
        if transform is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        _ensure_transform_can_be_copied(
            session,
            source=transform,
            target_project=project,
            user=user,
        )
        transform = _copy_transform_for_pipeline_node(
            session,
            source=transform,
            target_project=project,
            actor_id=actor_id,
        )
        try:
            definition = _bind_transform_node(
                session=session,
                project=project,
                definition=definition,
                node_key=node_key,
                transform=transform,
                operation_config_overrides=body.operation_config_overrides,
                actor_id=actor_id,
                user=user,
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineNotFoundError,
            ManagedPipelineValidationError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(transform)
        session.refresh(definition)
        return PipelineNodeTransformResponse(
            definition=_definition_read(session, definition),
            transform=TransformRead.model_validate(transform),
        )
