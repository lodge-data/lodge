"""Admin-gated FERPA flag toggle.

``PATCH /api/admin/projects/{project_id}/ferpa`` — toggle the
``ferpa_protected`` flag. Admin-only because flipping the flag
changes the compliance posture of every read going forward
(disclosure logging on / off) and is a legal declaration under
20 U.S.C. §1232g.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import assert_row_visible_to_caller, get_session
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import Project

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


class FerpaPatchRequest(BaseModel):
    ferpa_protected: bool


class FerpaResponse(BaseModel):
    project_id: uuid.UUID
    ferpa_protected: bool


@router.patch(
    "/projects/{project_id}/ferpa",
    response_model=FerpaResponse,
)
def patch_project_ferpa(
    project_id: uuid.UUID,
    body: FerpaPatchRequest,
    admin: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> FerpaResponse:
    """Toggle the FERPA protection flag. Every flip — on OR off —
    emits a ``ferpa.flag_changed`` audit event so the governance
    timeline is reconstructable even if the column is later
    updated directly via psql.

    Commit ordering is deliberate: the column write is committed
    FIRST, then ``record_event`` runs in its own transaction. If
    the audit write fails the flag change is still durable (the
    governance timeline loses one entry but the user isn't shown
    a fake-successful response). ``record_event`` commits
    internally (audit_log.py:129) + rolls back on error — issuing
    the column commit first prevents that rollback from reverting
    our flag change under us.
    """
    with get_session() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found",
            )
        assert_row_visible_to_caller(admin, project.tenant_id, detail="Project not found")
        prior = project.ferpa_protected
        project.ferpa_protected = body.ferpa_protected
        session.add(project)
        session.commit()
        # Audit emission runs in its own implicit transaction. A
        # failure here logs inside ``record_event`` and the flag
        # change is preserved — fail-open posture matches
        # ``record_disclosure`` in the read-path.
        try:
            record_event(
                session=session,
                event_type="ferpa.flag_changed",
                actor=admin,
                target_type="project",
                target_id=str(project_id),
                details={
                    "prior": prior,
                    "new": body.ferpa_protected,
                },
            )
        except Exception:
            logger.warning(
                "ferpa.flag_changed audit emission failed for project=%s; "
                "flag change is durable, audit row is missing",
                project_id,
                exc_info=True,
            )
        return FerpaResponse(project_id=project_id, ferpa_protected=body.ferpa_protected)
