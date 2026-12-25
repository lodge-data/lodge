"""Start a webhook-triggered pipeline run from inside Lodge with typed inputs."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.managed_pipelines.helpers import (
    _load_definition_project,
    _run_read,
    _to_http_error,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.pipelines import ManagedPipelineRun
from backend.models.pipelines.schemas import ManagedPipelineRunRead
from backend.modules.managed_pipelines.branch_trigger_events import start_branch_trigger_event
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.trigger_events import (
    TriggerRateLimitedError,
    admit_trigger_event,
    locked_webhook_triggers,
    start_trigger_event_run,
    validate_trigger_inputs,
)
from backend.modules.project_branches.service import active_branch
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

router = APIRouter()


class TriggerRunStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload: dict[str, Any] = Field(
        description="Trigger inputs, validated against the trigger's payload_schema."
    )
    event_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=180,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
        description=(
            "Idempotency key. Re-sending the same id with the same inputs returns the "
            "original run; omit it to always start a new run."
        ),
    )


@router.post(
    "/definitions/{definition_id}/triggers/{trigger_key}/runs",
    response_model=ManagedPipelineRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_trigger_run(
    definition_id: uuid.UUID,
    trigger_key: str,
    body: TriggerRunStartRequest,
    branch_header: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineRunRead:
    """Start a live run of a webhook trigger, exactly as a signed event would."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        if branch_header is not None and (
            active_branch(session, project=project, branch_id=branch_header) is None
        ):
            raise HTTPException(status_code=404, detail="active project branch not found")
        triggers = locked_webhook_triggers(session, definition.id, trigger_key)
        if not triggers:
            raise HTTPException(
                status_code=404,
                detail=f"no enabled webhook trigger {trigger_key!r} on this pipeline",
            )
        trigger = triggers[0]
        try:
            payload_bytes = validate_trigger_inputs(trigger, body.payload)
            admit_trigger_event(trigger)
        except ManagedPipelineValidationError as exc:
            raise _to_http_error(exc) from exc
        except TriggerRateLimitedError as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="trigger rate limit exceeded",
                headers={"Retry-After": str(exc.retry_after)},
            ) from exc
        try:
            event_id = body.event_id or f"manual-{uuid.uuid4()}"
            if branch_header is None:
                started = start_trigger_event_run(
                    session,
                    project=project,
                    definition=definition,
                    trigger=trigger,
                    event_id=event_id,
                    payload=body.payload,
                    payload_bytes=payload_bytes,
                    actor_id=actor_id,
                )
                run_id, duplicate = started.run_id, started.duplicate
            else:
                run_id, duplicate = start_branch_trigger_event(
                    session,
                    project=project,
                    definition=definition,
                    trigger=trigger,
                    branch_id=branch_header,
                    event_id=event_id,
                    payload=body.payload,
                    payload_bytes=payload_bytes,
                    actor_id=actor_id,
                )
        except (ManagedPipelineConflictError, ManagedPipelineValidationError) as exc:
            if branch_header is None:
                session.commit()
            else:
                session.rollback()
            raise _to_http_error(exc) from exc
        tenant_id = project.tenant_id
        session.commit()
        with selected_branch_scope(branch_header):
            if not duplicate:
                enqueue_managed_pipeline_advance(
                    run_id=run_id,
                    actor_id=actor_id,
                    tenant_id=tenant_id,
                    project_branch_id=branch_header,
                )
            run = session.get(ManagedPipelineRun, run_id)
            if run is None:
                raise HTTPException(status_code=404, detail="pipeline run not found")
            read = _run_read(session, run)
        return read
