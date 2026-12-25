"""Admin-gated IRB / ethics metadata endpoints.

``/api/admin/projects/{project_id}/irb`` — GET / PUT / DELETE.
Admin-only because IRB metadata is a legal compliance declaration:
flipping the protocol-active flag changes which gated reads succeed
and is non-trivial to audit retroactively if hand-edited via psql.

The PUT body mirrors :class:`backend.models.projects.projects.IrbMetadata`
exactly so callers don't have to map between two shapes. The
helper preserves field semantics: missing fields stay absent in
JSONB rather than stored as explicit nulls, so an operator
inspecting the column can distinguish "not set" from "deliberately
cleared".

Every write emits a hash-chained audit event (``irb.protocol_set``
or ``irb.protocol_cleared``) so the governance timeline is
reconstructable even if the column is later overwritten via SQL.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import assert_project_visible_to_caller, get_session
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import IrbMetadata
from backend.modules.compliance.irb import (
    IrbMetadataError,
    get_irb_metadata,
    set_irb_metadata,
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


@router.get(
    "/projects/{project_id}/irb",
    response_model=IrbMetadata | None,
)
def get_project_irb(
    project_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> IrbMetadata | None:
    """Return the project's IRB metadata, or ``null`` when no
    metadata has been set. ``404`` if the project doesn't exist —
    matches the error shape used by the sibling export-controls
    endpoint.
    """
    with get_session() as session:
        assert_project_visible_to_caller(session, admin, project_id)
        try:
            return get_irb_metadata(session, project_id)
        except IrbMetadataError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc


@router.put(
    "/projects/{project_id}/irb",
    response_model=IrbMetadata,
)
def put_project_irb(
    project_id: uuid.UUID,
    body: IrbMetadata,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> IrbMetadata:
    """Replace the project's IRB metadata. Body shape is the
    full ``IrbMetadata`` model; a partial update sends the
    full intended shape (omitting a field = clearing it from
    storage).

    Audit event ``irb.protocol_set`` carries the new
    ``protocol_number``, ``approval_date``, and
    ``expiration_date`` so the governance timeline can answer
    "which protocol was in force at any given time" without
    needing the JSONB column itself, which only reflects the
    current state.
    """
    with get_session() as session:
        assert_project_visible_to_caller(session, admin, project_id)
        try:
            stored = set_irb_metadata(session, project_id, body)
        except IrbMetadataError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        record_event(
            session=session,
            event_type="irb.protocol_set",
            actor=admin,
            target_type="project",
            target_id=str(project_id),
            details={
                "protocol_number": stored.protocol_number,
                "review_type": stored.review_type,
                "approval_date": (
                    stored.approval_date.isoformat() if stored.approval_date else None
                ),
                "expiration_date": (
                    stored.expiration_date.isoformat() if stored.expiration_date else None
                ),
                "consent_basis": stored.consent_basis,
            },
        )
        session.commit()
        return stored


@router.delete(
    "/projects/{project_id}/irb",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_project_irb(
    project_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> None:
    """Clear the project's IRB metadata. The protocol-active gate
    treats the project as **unregulated** afterwards (per
    ``assert_protocol_active``'s documented contract). Use
    sparingly — clearing doesn't retroactively unregulate
    already-collected data; it just unblocks the gate going
    forward."""
    with get_session() as session:
        assert_project_visible_to_caller(session, admin, project_id)
        try:
            prior = get_irb_metadata(session, project_id)
        except IrbMetadataError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        if prior is None:
            # Project exists but has no metadata — nothing to clear.
            # Return 204 idempotently (matches DELETE semantics) but
            # do NOT emit ``irb.protocol_cleared``: a "cleared" event
            # with all-null priors pollutes the compliance audit log
            # and mis-signals an action that didn't happen.
            return
        # Setting to None is "deliberately cleared" — the helper
        # writes JSON null. We persist via the project row directly
        # because set_irb_metadata insists on a non-None metadata
        # arg by signature.
        from backend.models.projects.projects import Project

        project = session.get(Project, project_id)
        # The get_irb_metadata call above already 404'd if missing,
        # so this is unreachable but typed-narrowed for mypy.
        assert project is not None
        project.irb_metadata = None
        session.add(project)
        record_event(
            session=session,
            event_type="irb.protocol_cleared",
            actor=admin,
            target_type="project",
            target_id=str(project_id),
            details={
                "prior_protocol_number": prior.protocol_number,
                "prior_expiration_date": (
                    prior.expiration_date.isoformat() if prior.expiration_date else None
                ),
            },
        )
        session.commit()
