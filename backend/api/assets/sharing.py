"""Named asset recipients, backed by canonical requirements and durable application."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError

from backend.api.admin_access.common import accountable_actor, audit, translate
from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import set_current_tenant_id
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access import sharing
from backend.modules.permissions.data_access.rule_store import RuleError

router = APIRouter(
    prefix="/projects/{project_id}/assets/{kind}/{asset_id}/sharing", tags=["asset-sharing"]
)


class Recipient(BaseModel):
    model_config = {"extra": "forbid"}
    principal_kind: sharing.RecipientKind
    principal_id: uuid.UUID
    role: Literal["viewer", "editor"]


class SharingUpdate(BaseModel):
    """Who can open the item, and which of them can change it.

    ``restricted``: only the named recipients open it; editors among them change it.
    ``project_view``: everyone in the project opens it; only named editors change it.
    ``project_edit``: everyone in the project opens it, and project editors change it.
    """

    model_config = {"extra": "forbid"}
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    general_access: sharing.GeneralAccess
    recipients: list[Recipient] = Field(default_factory=list, max_length=500)


def _admit(
    session, project_id: uuid.UUID, user: AuthUser, kind: AssetKind, asset_id: uuid.UUID
) -> uuid.UUID:
    if kind in {AssetKind.ONTOLOGY_WORKSPACE, AssetKind.ONTOLOGY_STUDIO}:
        raise HTTPException(422, "The Data Map uses project permissions, not file sharing")
    actor = accountable_actor(user)
    if not sharing.owns_private_item(session, project_id, kind, asset_id):
        verify_project_capability(session, project_id, user, "asset.share.override")
    project = session.get(Project, project_id)
    # The project path is an explicit scope for a global administrator. Keep
    # the operation reader in that exact tenant after project admission.
    if project is not None:
        set_current_tenant_id(project.tenant_id)
    return actor.user_id


@router.get("")
def read_sharing(
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        actor = _admit(session, project_id, user, kind, asset_id)
        try:
            return sharing.sharing_state(session, project_id, kind, asset_id, actor)
        except (PermissionError, RuleError, DBAPIError) as exc:
            raise translate(exc) from exc


@router.put("")
def update_sharing(
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    body: SharingUpdate,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        actor = _admit(session, project_id, user, kind, asset_id)
        try:
            result = sharing.update_sharing(
                session,
                project_id,
                kind,
                asset_id,
                actor,
                expected_revision=body.expected_revision,
                general_access=body.general_access,
                recipients=[recipient.model_dump(mode="json") for recipient in body.recipients],
            )
        except (PermissionError, RuleError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "asset.sharing.updated",
            kind,
            asset_id,
            {
                "project_id": str(project_id),
                "general_access": body.general_access,
                "recipients": len(body.recipients),
                "editors": sum(1 for r in body.recipients if r.role == "editor"),
                "recipient_identities": [r.model_dump(mode="json") for r in body.recipients],
                "revision": result["revision"],
            },
        )
        session.commit()
    if result.get("latest_job_id"):
        from backend.workers.access_governance import kick_access_governance

        kick_access_governance()
    return result


@router.get("/options")
def search_recipients(
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    principal_kind: sharing.RecipientKind | None = Query(default=None),
    search: str = Query(default="", max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        actor = _admit(session, project_id, user, kind, asset_id)
        try:
            return sharing.sharing_options(
                session,
                project_id,
                kind,
                asset_id,
                actor,
                principal_kind=principal_kind,
                query=search.strip(),
                limit=limit,
                offset=offset,
            )
        except (PermissionError, RuleError, DBAPIError) as exc:
            raise translate(exc) from exc


@router.get("/jobs")
def list_jobs(
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        actor = _admit(session, project_id, user, kind, asset_id)
        try:
            return sharing.sharing_jobs(
                session, project_id, kind, asset_id, actor, limit=limit, offset=offset
            )
        except (PermissionError, RuleError, DBAPIError) as exc:
            raise translate(exc) from exc


@router.get("/jobs/{work_id}")
def get_job(
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    work_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        actor = _admit(session, project_id, user, kind, asset_id)
        try:
            jobs = sharing.sharing_jobs(session, project_id, kind, asset_id, actor, work_id=work_id)
        except (PermissionError, RuleError, DBAPIError) as exc:
            raise translate(exc) from exc
        if not jobs["jobs"]:
            raise HTTPException(status_code=404, detail="Sharing job not found")
        return jobs["jobs"][0]


@router.post("/jobs/{work_id}/{action}", status_code=202)
def control_job(
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    work_id: uuid.UUID,
    action: Literal["cancel", "retry"],
    user: AuthUser = Depends(get_current_user),
) -> dict[str, bool]:
    with get_session() as session:
        actor = _admit(session, project_id, user, kind, asset_id)
        try:
            changed = sharing.control_sharing_job(
                session, project_id, kind, asset_id, actor, work_id, action
            )
        except (PermissionError, RuleError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            f"asset.sharing.{action}",
            "access_work",
            work_id,
            {"project_id": str(project_id), "asset_id": str(asset_id), "changed": changed},
        )
        session.commit()
    if action == "retry" and changed:
        from backend.workers.access_governance import kick_access_governance

        kick_access_governance()
    return {"changed": changed}
