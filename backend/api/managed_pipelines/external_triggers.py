"""Admin lifecycle and public ingress for managed-pipeline external triggers."""

from __future__ import annotations

import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.managed_pipelines.helpers import _load_definition_project
from backend.core.auth.base import AuthUser
from backend.core.db.service_endpoints import service_endpoint_scope
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineExternalTriggerDelivery,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import start_pipeline_run
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.external_triggers import (
    MAX_EXTERNAL_EVENT_BYTES,
    TRIGGER_PAYLOAD_FINGERPRINT_KEY,
    external_credential,
    provision_external_trigger,
    validate_external_payload,
    verify_external_signature,
)
from backend.modules.managed_pipelines.trigger_events import (
    TriggerRateLimitedError,
    admit_trigger_event,
    start_trigger_event_run,
)
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

admin_router = APIRouter()
public_router = APIRouter(prefix="/external-triggers", tags=["external-triggers"])


class ExternalTriggerProvisionRead(BaseModel):
    trigger_id: uuid.UUID
    endpoint_path: str
    secret: str
    secret_hint: str
    signature_header: str = "X-Lodge-Signature"
    timestamp_header: str = "X-Lodge-Timestamp"
    event_id_header: str = "X-Lodge-Event-Id"


class ExternalTriggerStatusRead(BaseModel):
    trigger_id: uuid.UUID
    endpoint_path: str
    provisioned: bool
    secret_hint: str | None = None


class ExternalTriggerDeliveryRead(BaseModel):
    id: uuid.UUID
    trigger_id: uuid.UUID
    event_id: str
    status: str
    run_id: uuid.UUID | None
    payload_sha256: str
    error: str | None
    created_at: datetime


class ExternalTriggerAcceptedRead(BaseModel):
    delivery_id: uuid.UUID | None
    run_id: uuid.UUID
    event_id: str
    duplicate: bool = False


@admin_router.post(
    "/triggers/{trigger_id}/external-secret",
    response_model=ExternalTriggerProvisionRead,
)
def rotate_external_trigger_secret(
    trigger_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ExternalTriggerProvisionRead:
    with get_session() as session:
        trigger, _definition, _project = _admin_trigger(session, trigger_id, user)
        provisioned = provision_external_trigger(session, trigger=trigger)
        session.commit()
        return ExternalTriggerProvisionRead(
            trigger_id=trigger.id,
            endpoint_path=_endpoint_path(trigger.id),
            secret=provisioned.secret,
            secret_hint=provisioned.secret_hint,
        )


@admin_router.get(
    "/triggers/{trigger_id}/external-status",
    response_model=ExternalTriggerStatusRead,
)
def get_external_trigger_status(
    trigger_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ExternalTriggerStatusRead:
    with get_session() as session:
        trigger, _definition, _project = _admin_trigger(session, trigger_id, user)
        credential = external_credential(session, trigger.id)
        return ExternalTriggerStatusRead(
            trigger_id=trigger.id,
            endpoint_path=_endpoint_path(trigger.id),
            provisioned=credential is not None,
            secret_hint=credential.secret_hint if credential else None,
        )


@admin_router.get(
    "/triggers/{trigger_id}/external-deliveries",
    response_model=list[ExternalTriggerDeliveryRead],
)
def list_external_trigger_deliveries(
    trigger_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> list[ExternalTriggerDeliveryRead]:
    with get_session() as session:
        trigger, _definition, _project = _admin_trigger(session, trigger_id, user)
        rows = session.exec(
            select(ManagedPipelineExternalTriggerDelivery)
            .where(ManagedPipelineExternalTriggerDelivery.trigger_id == trigger.id)
            .order_by(col(ManagedPipelineExternalTriggerDelivery.created_at).desc())
            .limit(100)
        ).all()
        return [
            ExternalTriggerDeliveryRead.model_validate(row, from_attributes=True) for row in rows
        ]


@admin_router.post(
    "/triggers/{trigger_id}/external-test",
    response_model=ExternalTriggerAcceptedRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def test_external_trigger(
    trigger_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ExternalTriggerAcceptedRead:
    with get_session() as session:
        trigger, definition, project = _admin_trigger(session, trigger_id, user)
        payload = (trigger.config or {}).get("test_payload")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="external trigger test_payload is required")
        try:
            validate_external_payload(trigger, payload)
            run = start_pipeline_run(
                session,
                project=project,
                definition_id=definition.id,
                trigger_reason="webhook",
                actor_id=parse_actor(user),
                trigger_id=trigger.id,
                input_fingerprints={TRIGGER_PAYLOAD_FINGERPRINT_KEY: payload},
                target_node_keys=list((trigger.config or {}).get("target_node_keys") or []),
                start_node_keys=list((trigger.config or {}).get("start_node_keys") or []),
                include_downstream=True,
                advance_immediately=False,
            )
        except (ManagedPipelineConflictError, ManagedPipelineValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        enqueue_managed_pipeline_advance(
            run_id=run.id, actor_id=parse_actor(user), tenant_id=run.tenant_id
        )
        return ExternalTriggerAcceptedRead(
            delivery_id=None,
            run_id=run.id,
            event_id="manual-sample",
        )


@public_router.post(
    "/{trigger_id}/events",
    response_model=ExternalTriggerAcceptedRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def receive_external_trigger_event(
    trigger_id: uuid.UUID,
    request: Request,
    x_lodge_timestamp: str = Header(alias="X-Lodge-Timestamp"),
    x_lodge_event_id: str = Header(
        alias="X-Lodge-Event-Id",
        min_length=1,
        max_length=180,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
    ),
    x_lodge_signature: str = Header(alias="X-Lodge-Signature"),
) -> ExternalTriggerAcceptedRead:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_EXTERNAL_EVENT_BYTES:
                raise HTTPException(status_code=413, detail="external event payload is too large")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid Content-Length") from exc
    chunks: list[bytes] = []
    received_bytes = 0
    async for chunk in request.stream():
        received_bytes += len(chunk)
        if received_bytes > MAX_EXTERNAL_EVENT_BYTES:
            raise HTTPException(status_code=413, detail="external event payload is too large")
        chunks.append(chunk)
    body = b"".join(chunks)
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="external event body must be JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="external event body must be a JSON object")

    with (
        get_session() as session,
        service_endpoint_scope(session, "trigger", trigger_id),
    ):
        trigger = session.exec(
            select(ManagedPipelineTrigger)
            .where(ManagedPipelineTrigger.id == trigger_id)
            .with_for_update()
        ).first()
        if trigger is None or trigger.trigger_type != "webhook" or not trigger.enabled:
            raise HTTPException(status_code=404, detail="external trigger not found")
        definition = visible_scoped_row_or_none(
            session,
            ManagedPipelineDefinition,
            trigger.definition_id,
        )
        if (
            definition is None
            or definition.archived_at is not None
            or not definition.triggers_enabled
            or definition.project_id != trigger.project_id
            or definition.tenant_id != trigger.tenant_id
        ):
            raise HTTPException(status_code=409, detail="external trigger pipeline is not active")
        credential = external_credential(session, trigger.id)
        if credential is None:
            raise HTTPException(status_code=409, detail="external trigger is not provisioned")
        try:
            verify_external_signature(
                credential,
                timestamp=x_lodge_timestamp,
                event_id=x_lodge_event_id,
                body=body,
                signature=x_lodge_signature,
            )
        except ManagedPipelineValidationError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        try:
            admit_trigger_event(trigger)
        except TriggerRateLimitedError as exc:
            raise HTTPException(
                status_code=429,
                detail="external trigger rate limit exceeded",
                headers={"Retry-After": str(exc.retry_after)},
            ) from exc
        try:
            validate_external_payload(trigger, payload)
        except ManagedPipelineValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        project = session.get(Project, trigger.project_id)
        if project is None or project.tenant_id != trigger.tenant_id:
            raise HTTPException(status_code=404, detail="external trigger not found")
        try:
            started = start_trigger_event_run(
                session,
                project=project,
                definition=definition,
                trigger=trigger,
                event_id=x_lodge_event_id,
                payload=payload,
                payload_bytes=body,
                service_identity=f"external-trigger:{trigger.id}",
            )
        except (ManagedPipelineConflictError, ManagedPipelineValidationError) as exc:
            session.commit()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        if not started.duplicate:
            enqueue_managed_pipeline_advance(
                run_id=started.run_id, actor_id=None, tenant_id=trigger.tenant_id
            )
        return ExternalTriggerAcceptedRead(
            delivery_id=started.delivery.id,
            run_id=started.run_id,
            event_id=x_lodge_event_id,
            duplicate=started.duplicate,
        )


def _admin_trigger(session, trigger_id: uuid.UUID, user: AuthUser):
    trigger = session.get(ManagedPipelineTrigger, trigger_id)
    if trigger is None or trigger.trigger_type != "webhook":
        raise HTTPException(status_code=404, detail="external trigger not found")
    definition = visible_scoped_row_or_none(
        session,
        ManagedPipelineDefinition,
        trigger.definition_id,
    )
    if definition is None or definition.project_id != trigger.project_id:
        raise HTTPException(status_code=404, detail="external trigger not found")
    project, definition = _load_definition_project(session, definition.id, user)
    if project.tenant_id != trigger.tenant_id or definition.tenant_id != project.tenant_id:
        raise HTTPException(status_code=404, detail="external trigger not found")
    return trigger, definition, project


def _endpoint_path(trigger_id: uuid.UUID) -> str:
    return f"/api/external-triggers/{trigger_id}/events"
