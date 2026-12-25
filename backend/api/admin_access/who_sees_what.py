"""Who sees what: spot checks of a drafted change, and the live state.

Spot checks read the preview a change already computed. The live view runs on
the governance worker and reads the rows the database policies enforce, so
after approval it confirms what people can actually open. Both reveal how
records are classified, so both need ``access.check``. Agents may call them,
so an agent can check its own draft before asking a person to approve it.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator

from backend.api.admin_access.change_sets import load_change, load_project
from backend.api.admin_access.who_sees_what_schemas import (
    PersonSpotCheck,
    RecordSpotCheck,
    WhoSeesWhatJob,
    WhoSeesWhatStarted,
)
from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.modules.permissions.access_changes import spot_checks
from backend.modules.permissions.access_changes.live import RESULT_KIND
from backend.modules.permissions.data_access import work
from backend.workers.access_governance import kick_access_governance

router = APIRouter()

PrincipalKind = Literal["user", "service_account", "guest"]


class WhoSeesWhatRequest(BaseModel):
    model_config = {"extra": "forbid"}

    view: Literal["summary", "person", "record"] = "summary"
    change_set_id: uuid.UUID | None = None
    principal_kind: PrincipalKind | None = None
    principal_id: str | None = Field(default=None, min_length=1, max_length=200)
    record_id: uuid.UUID | None = None
    group: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def exact_subject(self):
        person = self.principal_kind is not None and self.principal_id is not None
        if (self.view == "person") != person:
            raise ValueError("A person view names exactly one person, and only it does")
        if (self.view == "record") != (self.record_id is not None):
            raise ValueError("A record view names exactly one record, and only it does")
        if self.change_set_id is not None and self.view != "summary":
            raise ValueError("Compare with a change in the summary view")
        return self


def _preview(session, project_id: uuid.UUID, change_id: uuid.UUID) -> spot_checks.PreviewIndex:
    row = load_change(session, project_id, change_id)
    preview = (
        spot_checks.load_preview(session, project_id, row.preview_job_id)
        if row.preview_job_id
        else None
    )
    if preview is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The preview of this change is not ready. Read the change again shortly.",
        )
    return preview


@router.get(
    "/projects/{project_id}/change-sets/{change_id}/people/{principal_kind}/{principal_id}",
    response_model=PersonSpotCheck,
    status_code=status.HTTP_200_OK,
)
def explain_change_for_person(
    project_id: uuid.UUID,
    change_id: uuid.UUID,
    principal_kind: PrincipalKind,
    principal_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.check")),
) -> dict[str, Any]:
    """After this change, which records this person sees, with why. Changes come first."""
    with get_session() as session:
        load_project(session, project_id, user)
        preview = _preview(session, project_id, change_id)
    found = spot_checks.person_check(
        preview, f"{principal_kind}:{principal_id}", limit=limit, offset=offset
    )
    if found is None:
        raise HTTPException(status_code=404, detail="That person has no access in this project")
    return found


@router.get(
    "/projects/{project_id}/change-sets/{change_id}/records/{record_id}",
    response_model=RecordSpotCheck,
    status_code=status.HTTP_200_OK,
)
def explain_change_for_record(
    project_id: uuid.UUID,
    change_id: uuid.UUID,
    record_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.check")),
) -> dict[str, Any]:
    """After this change, who sees this record, with why."""
    with get_session() as session:
        load_project(session, project_id, user)
        preview = _preview(session, project_id, change_id)
    found = spot_checks.record_check(preview, str(record_id))
    if found is None:
        raise HTTPException(
            status_code=404, detail="This change does not affect who sees that record"
        )
    return found


@router.post(
    "/projects/{project_id}/who-sees-what",
    response_model=WhoSeesWhatStarted,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_who_sees_what(
    project_id: uuid.UUID,
    body: WhoSeesWhatRequest,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.check")),
) -> dict[str, Any]:
    """Queue a read of who can open what right now. Poll the returned job."""
    with get_session() as session:
        load_project(session, project_id, user)
        if body.change_set_id is not None:
            load_change(session, project_id, body.change_set_id)
        job_id = work.enqueue_job(
            session,
            project_id,
            "check_access",
            body.model_dump(mode="json", exclude_none=True),
            uuid.UUID(str(user.user_id)),
        )
        session.commit()
    kick_access_governance()
    return {"job_id": job_id}


@router.get(
    "/projects/{project_id}/who-sees-what/{job_id}",
    response_model=WhoSeesWhatJob,
    status_code=status.HTTP_200_OK,
)
def get_who_sees_what(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.check")),
) -> dict[str, Any]:
    """The live view's progress, and its result once it finished."""
    with get_session() as session:
        load_project(session, project_id, user)
        job = work.get_job(session, project_id, job_id)
    result = (job or {}).get("result") or {}
    if (
        job is None
        or job["kind"] != "check_access"
        or (result and result.get("kind") != RESULT_KIND)
    ):
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": str(job["id"]),
        "status": job["status"],
        "error": job["error"],
        "result": job["result"],
    }
