"""Service-authenticated admission for collaboration connections and messages."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.deps import get_session
from backend.api.realtime.principal import realtime_principal_scope
from backend.config import settings
from backend.core.auth.realtime_service import realtime_service_authenticated
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.documents.collab_documents import CollabDocument
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import AdmissionRefused, settle
from backend.modules.metering.policy import REALTIME_SERVICE_UNCONFIGURED
from backend.modules.metering.resources import admit_scoped_resources, resource_policy

logger = logging.getLogger(__name__)

router = APIRouter()


def require_internal_token(request: Request) -> None:
    if not realtime_service_authenticated(request):
        raise HTTPException(status_code=403, detail="Realtime service authentication required")


def metering_context(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    from backend.api.realtime.internal import (
        _ensure_realtime_token_matches_document,
        _project_branch_scope,
    )

    with get_session() as session:
        with (
            selected_branch_scope(_project_branch_scope(payload)),
            realtime_principal_scope(session, payload),
        ):
            collab = session.get(CollabDocument, uuid.UUID(payload["collab_document_id"]))
        if collab is None:
            raise HTTPException(status_code=403, detail="Collaboration document unavailable")
        _ensure_realtime_token_matches_document(payload, collab)
        policies = [resource_policy(session, None)]
        if collab.tenant_id is not None:
            policies.append(resource_policy(session, collab.tenant_id))
        required = any(policy and policy.requires_realtime_service() for policy in policies)
        if required and not settings.realtime_service_token:
            # Not an authentication failure: the deployment cannot meter the
            # limits it was given, so admission is refused for every caller
            # in this scope. Say so in the log and in a status the
            # collaboration server reports distinctly to the editor.
            logger.error(
                "Refusing collaboration for tenant %s: %s",
                collab.tenant_id,
                REALTIME_SERVICE_UNCONFIGURED,
            )
            raise HTTPException(status_code=503, detail=REALTIME_SERVICE_UNCONFIGURED)
        enabled = any(policies) and bool(settings.realtime_service_token)
        if required or enabled:
            require_internal_token(request)
        return {
            "resource_metering": enabled,
            "tenant_id": str(collab.tenant_id) if collab.tenant_id else None,
        }


class RealtimeResourceRequest(BaseModel):
    action: Literal["connect", "message", "disconnect"]
    connection_id: uuid.UUID
    tenant_id: uuid.UUID | None = None
    token: str | None = Field(default=None, max_length=16384)


@router.post("/resources")
def meter_realtime_resources(
    body: RealtimeResourceRequest, _service: None = Depends(require_internal_token)
) -> dict[str, bool]:
    from backend.api.realtime.internal import (
        _decode_realtime_collab_token,
        _ensure_realtime_token_matches_document,
        _project_branch_scope,
    )

    with get_session() as session:
        project_id = None
        if body.action == "connect":
            payload = _decode_realtime_collab_token(body.token or "")
            with (
                selected_branch_scope(_project_branch_scope(payload)),
                realtime_principal_scope(session, payload),
            ):
                collab = session.get(CollabDocument, uuid.UUID(payload["collab_document_id"]))
            if collab is None or collab.tenant_id != body.tenant_id:
                raise HTTPException(status_code=403, detail="Collaboration tenant mismatch")
            _ensure_realtime_token_matches_document(payload, collab)
            project_id = collab.project_id
        scopes = [None, body.tenant_id] if body.tenant_id is not None else [None]
        operation_ids = [
            uuid.uuid5(body.connection_id, str(scope or "deployment")) for scope in scopes
        ]
        query = select(UsageAdmission).where(
            col(UsageAdmission.operation_id).in_(operation_ids),
            UsageAdmission.metric == "realtime_connection_ms",
            col(UsageAdmission.details)["source_tenant_id"].astext
            == str(body.tenant_id or "deployment"),
        )
        if body.action == "disconnect":
            # Lock before deciding, in id order, so an overlapping disconnect
            # waits and then sees (populate_existing) the first's settlement
            # instead of settling a second, different elapsed time.
            query = (
                query.order_by(col(UsageAdmission.id))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        connections = session.exec(query).all()
        try:
            if body.action == "connect":
                rows = admit_scoped_resources(
                    session,
                    tenant_id=body.tenant_id,
                    project_id=project_id,
                    quantities={"realtime_connection_ms": 1},
                    operation_id=body.connection_id,
                    kind="connection",
                )
                for row in rows:
                    row.details = {
                        **row.details,
                        "collab_document_id": payload["collab_document_id"],
                        "source_tenant_id": str(body.tenant_id or "deployment"),
                    }
            elif body.action == "message":
                if not connections or any(row.actual is not None for row in connections):
                    raise HTTPException(
                        status_code=409, detail="Collaboration connection is not active"
                    )
                rows = admit_scoped_resources(
                    session,
                    tenant_id=body.tenant_id,
                    project_id=(
                        uuid.UUID(connections[0].details["project_id"])
                        if connections[0].details.get("project_id")
                        else None
                    ),
                    quantities={"realtime_messages": 1},
                    operation_id=uuid.uuid4(),
                    kind="operation",
                )
                for row in rows:
                    settle(session, admission_id=row.id, tenant_id=row.tenant_id, actual=1)
            else:
                now = datetime.now(timezone.utc)
                for row in connections:
                    if row.actual is None:
                        settle(
                            session,
                            admission_id=row.id,
                            tenant_id=row.tenant_id,
                            actual=max(0, int((now - row.started_at).total_seconds() * 1000)),
                        )
        except AdmissionRefused as exc:
            raise HTTPException(
                status_code=429, detail="Collaboration allowance exhausted"
            ) from exc
        session.commit()
    return {"ok": True}
