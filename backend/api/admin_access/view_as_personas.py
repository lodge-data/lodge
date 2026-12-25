"""Saved personas per project, and side-by-side counts of what each can open.

Reading personas needs ``access.rules.read``; saving, changing and removing
them is browser-only and needs ``access.rules.write``, like starting a
view-as session. The comparison runs on the governance worker over the rows
the database policies enforce, so it needs ``access.check`` like the live
"who sees what" view it shares records with.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from backend.api.admin_access.change_sets import load_project
from backend.api.admin_access.common import accountable_actor, audit
from backend.api.admin_access.view_as import SubjectBody
from backend.api.auth.tenant_capabilities import (
    require_project_confined_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.modules.permissions.data_access import work
from backend.modules.permissions.view_as import personas
from backend.modules.permissions.view_as.compare import MAX_COMPARED, RESULT_KIND
from backend.modules.permissions.view_as.subjects import SubjectError
from backend.workers.access_governance import kick_access_governance

router = APIRouter()


class PersonaBody(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=1, max_length=120)
    subject: SubjectBody


class CompareRequest(BaseModel):
    model_config = {"extra": "forbid"}

    persona_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_COMPARED)


def _refused(exc: Exception) -> HTTPException:
    if isinstance(exc, personas.PersonaConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get("/projects/{project_id}/personas", status_code=status.HTTP_200_OK)
def list_personas(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """The project's personas, each named as it is today."""
    with get_session() as session:
        project = load_project(session, project_id, user)
        return {
            "personas": [
                personas.as_json(session, project, row)
                for row in personas.list_personas(session, project)
            ],
            "max": personas.MAX_PERSONAS,
            "compare_max": MAX_COMPARED,
        }


@router.post("/projects/{project_id}/personas", status_code=status.HTTP_201_CREATED)
def create_persona(
    project_id: uuid.UUID,
    body: PersonaBody,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        project = load_project(session, project_id, user)
        subject = body.subject.subject()
        try:
            row = personas.create(session, project, actor.user_id, body.name, subject)
        except (SubjectError, personas.PersonaConflict) as exc:
            raise _refused(exc) from None
        audit(
            session,
            user,
            "access.persona.created",
            "access_persona",
            row.id,
            {"project_id": str(project_id), "name": row.name, **subject.as_json()},
        )
        session.commit()
        session.refresh(row)
        return personas.as_json(session, project, row)


@router.put("/projects/{project_id}/personas/{persona_id}", status_code=status.HTTP_200_OK)
def update_persona(
    project_id: uuid.UUID,
    persona_id: uuid.UUID,
    body: PersonaBody,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    accountable_actor(user)
    with get_session() as session:
        project = load_project(session, project_id, user)
        row = personas.get_persona(session, project, persona_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Persona not found")
        subject = body.subject.subject()
        try:
            personas.update(session, project, row, body.name, subject)
        except (SubjectError, personas.PersonaConflict) as exc:
            raise _refused(exc) from None
        audit(
            session,
            user,
            "access.persona.updated",
            "access_persona",
            row.id,
            {"project_id": str(project_id), "name": row.name, **subject.as_json()},
        )
        session.commit()
        session.refresh(row)
        return personas.as_json(session, project, row)


@router.delete(
    "/projects/{project_id}/personas/{persona_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_persona(
    project_id: uuid.UUID,
    persona_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> Response:
    """Remove a persona. Sessions started from it keep their record of who was viewed."""
    accountable_actor(user)
    with get_session() as session:
        project = load_project(session, project_id, user)
        row = personas.get_persona(session, project, persona_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Persona not found")
        audit(
            session,
            user,
            "access.persona.deleted",
            "access_persona",
            row.id,
            {"project_id": str(project_id), "name": row.name},
        )
        session.delete(row)
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/personas/compare", status_code=status.HTTP_202_ACCEPTED)
def start_persona_compare(
    project_id: uuid.UUID,
    body: CompareRequest,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.check")),
) -> dict[str, Any]:
    """Queue side-by-side counts of what each persona can open. Poll the returned job."""
    with get_session() as session:
        project = load_project(session, project_id, user)
        known = {row.id for row in personas.list_personas(session, project)}
        if not set(body.persona_ids) <= known:
            raise HTTPException(status_code=404, detail="A persona to compare was not found")
        job_id = work.enqueue_job(
            session,
            project_id,
            "check_access",
            {"persona_ids": [str(value) for value in dict.fromkeys(body.persona_ids)]},
            uuid.UUID(str(user.user_id)),
        )
        session.commit()
    kick_access_governance()
    return {"id": str(job_id)}


@router.get("/projects/{project_id}/personas/compare/{job_id}", status_code=status.HTTP_200_OK)
def get_persona_compare(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("access.check")),
) -> dict[str, Any]:
    """The comparison's progress, and its counts once it finished, shaped like any access job."""
    with get_session() as session:
        load_project(session, project_id, user)
        job = work.get_job(session, project_id, job_id)
    payload_kind = ((job or {}).get("result") or {}).get("kind")
    if job is None or job["kind"] != "check_access" or payload_kind not in (None, RESULT_KIND):
        raise HTTPException(status_code=404, detail="Job not found")
    return job
