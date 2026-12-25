"""Admin-gated export-controls classification endpoints.

``/api/admin/projects/{project_id}/export-controls`` — GET / PUT /
DELETE. Admin-only because classifying research data as ITAR / EAR
is a legal declaration with compliance consequences; it's not a
per-user configuration knob.

Plus ``/api/admin/users/{user_id}/us-person-certified`` PATCH — the
other half of the gate. Admin flips this flag after reviewing the
user's documentation out-of-band (passport, green card, I-9).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    assert_project_visible_to_caller,
    assert_row_visible_to_caller,
    get_session,
    parse_actor,
)
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.modules.compliance.export_controls import (
    ExportClassification,
    ExportControls,
    ExportControlsError,
    clear_export_controls,
    get_export_controls,
    set_export_controls,
)

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin",
    tags=["admin", "compliance"],
    dependencies=[
        Depends(require_enterprise_admin_entitlement),
        Depends(require_plan_feature("compliance")),
    ],
)


class ExportControlsWriteRequest(BaseModel):
    classification: ExportClassification
    justification: str | None = None


class UsPersonPatchRequest(BaseModel):
    us_person_certified: bool


class ExportControlsResponse(BaseModel):
    project_id: uuid.UUID
    classification: ExportClassification | None
    justification: str | None
    declared_by: uuid.UUID | None
    declared_at: datetime | None


def _serialize(project_id: uuid.UUID, metadata: ExportControls | None) -> ExportControlsResponse:
    if metadata is None:
        return ExportControlsResponse(
            project_id=project_id,
            classification=None,
            justification=None,
            declared_by=None,
            declared_at=None,
        )
    return ExportControlsResponse(
        project_id=project_id,
        classification=metadata.classification,
        justification=metadata.justification,
        declared_by=metadata.declared_by,
        declared_at=metadata.declared_at,
    )


@router.get(
    "/projects/{project_id}/export-controls",
    response_model=ExportControlsResponse,
)
def get_project_export_controls(
    project_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> ExportControlsResponse:
    with get_session() as session:
        assert_project_visible_to_caller(session, admin, project_id)
        try:
            metadata = get_export_controls(session, project_id)
        except ExportControlsError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return _serialize(project_id, metadata)


@router.put(
    "/projects/{project_id}/export-controls",
    response_model=ExportControlsResponse,
)
def put_project_export_controls(
    project_id: uuid.UUID,
    body: ExportControlsWriteRequest,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> ExportControlsResponse:
    """Classify a project. Stamps ``declared_by`` + ``declared_at``
    on the row with the CURRENT admin — re-classifications
    overwrite the previous declarer. Historical declarers are
    preserved in the hash-chained ``audit_log`` stream,
    which is the tamper-evident source of truth for who first
    classified what and when. The export_controls JSONB column
    reflects only the current state; auditors reconstruct the
    timeline from the audit events below.
    """
    with get_session() as session:
        assert_project_visible_to_caller(session, admin, project_id)
        try:
            prior = get_export_controls(session, project_id)
        except ExportControlsError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        metadata = ExportControls(
            classification=body.classification,
            justification=body.justification,
            declared_by=parse_actor(admin),
            declared_at=datetime.now(timezone.utc),
        )
        try:
            set_export_controls(session, project_id, metadata)
        except ExportControlsError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        # Hash-chained audit event. The classification itself is
        # captured in ``details`` — auditor reading the log can see
        # every declaration + re-declaration in order. This is
        # the durable history; the JSONB column is just the
        # current snapshot.
        record_event(
            session=session,
            event_type="export_controls.classified",
            actor=admin,
            target_type="project",
            target_id=str(project_id),
            details={
                "classification": metadata.classification,
                "justification": metadata.justification,
                "prior_classification": (prior.classification if prior is not None else None),
            },
        )
        session.commit()
        return _serialize(project_id, metadata)


@router.delete(
    "/projects/{project_id}/export-controls",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_project_export_controls(
    project_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> None:
    """Clear the classification — the project returns to the
    unrestricted default. Use sparingly: removing a classification
    after data has been collected doesn't retroactively declassify
    the data, it just unblocks the gate. Emits a hash-chained
    audit event so declassifications are as tamper-evident as
    classifications."""
    with get_session() as session:
        assert_project_visible_to_caller(session, admin, project_id)
        try:
            prior = get_export_controls(session, project_id)
        except ExportControlsError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        try:
            clear_export_controls(session, project_id)
        except ExportControlsError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="export_controls.cleared",
            actor=admin,
            target_type="project",
            target_id=str(project_id),
            details={
                "prior_classification": (prior.classification if prior is not None else None),
            },
        )
        session.commit()


class UsPersonResponse(BaseModel):
    user_id: uuid.UUID
    us_person_certified: bool


@router.patch(
    "/users/{user_id}/us-person-certified",
    response_model=UsPersonResponse,
)
def patch_user_us_person_certified(
    user_id: uuid.UUID,
    body: UsPersonPatchRequest,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> UsPersonResponse:
    """Flip the per-user US-person-certified flag. Admin-only
    because the flag is a legal attestation — flipping it to
    True on the wrong person is the kind of thing that turns
    into an export-violation finding."""
    with get_session() as session:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )
        assert_row_visible_to_caller(admin, user.tenant_id, detail="User not found")
        user.us_person_certified = body.us_person_certified
        session.add(user)
        session.commit()
        return UsPersonResponse(user_id=user.id, us_person_certified=user.us_person_certified)
