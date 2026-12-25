"""Persona checks: each persona held to its expectations and to what was accepted.

Reading a check and running one need ``access.check``: the result names the
records each persona opens, which reveals how they are classified. Writing a
persona's expectations and accepting drift change what the check holds people
to, so both need ``access.rules.write`` and a person, like saving a persona.
All four are browser-only, like the persona screens they extend.

Reading the check also returns ``records``: what each listed record is, read
for the caller at request time, so a name or value reaches only a caller
allowed to read that record. Running and accepting return the bare check; the
screen reads it again after either.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.admin_access.change_sets import load_project
from backend.api.admin_access.common import accountable_actor, audit
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.base import utcnow
from backend.modules.permissions.view_as import checks, personas
from backend.modules.permissions.view_as.check_records import describe_records
from backend.modules.permissions.view_as.expectations import (
    MAX_EXPECTATIONS,
    ExpectationError,
    parse_expectations,
)
from backend.workers.access_governance import kick_access_governance

router = APIRouter()


class ExpectationBody(BaseModel):
    model_config = {"extra": "forbid"}

    group: str = Field(min_length=3, max_length=300)
    expect: Literal["none", "some", "all", "at_most"]
    max: int | None = Field(default=None, ge=0)


class ExpectationsBody(BaseModel):
    model_config = {"extra": "forbid"}

    expectations: list[ExpectationBody] = Field(max_length=MAX_EXPECTATIONS)


class AcceptItem(BaseModel):
    model_config = {"extra": "forbid"}

    persona_id: uuid.UUID
    group: str = Field(min_length=3, max_length=300)


class AcceptBody(BaseModel):
    model_config = {"extra": "forbid"}

    fingerprint: str = Field(min_length=64, max_length=64)
    # The changes to accept; left out, every change the check listed is accepted.
    items: list[AcceptItem] | None = Field(default=None, min_length=1, max_length=1000)


@router.get("/projects/{project_id}/persona-checks", status_code=status.HTTP_200_OK)
def get_persona_checks(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.check")),
) -> dict[str, Any]:
    """The last persona check, and whether another is queued."""
    with get_session() as session:
        load_project(session, project_id, user)
        state = checks.state_json(session, project_id)
        return {**state, "records": describe_records(session, project_id, state["result"])}


@router.post("/projects/{project_id}/persona-checks", status_code=status.HTTP_202_ACCEPTED)
def run_persona_checks(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.check")),
) -> dict[str, Any]:
    """Check every persona now. Returns the queued job, or the one already queued."""
    actor = accountable_actor(user)
    with get_session() as session:
        load_project(session, project_id, user)
        job_id = checks.enqueue(session, project_id, "manual", actor.user_id)
        session.commit()
        state = checks.state_json(session, project_id)
    kick_access_governance()
    return {"job_id": str(job_id) if job_id else None, "state": state}


@router.post("/projects/{project_id}/persona-checks/accept", status_code=status.HTTP_200_OK)
def accept_persona_drift(
    project_id: uuid.UUID,
    body: AcceptBody,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Accept what the named drifted personas open now, or every one when none are named.

    Broken expectations stay broken.
    """
    actor = accountable_actor(user)
    only = (
        None if body.items is None else [(str(item.persona_id), item.group) for item in body.items]
    )
    with get_session() as session:
        load_project(session, project_id, user)
        try:
            accepted = checks.accept_drift(
                session, project_id, actor.user_id, body.fingerprint, only
            )
        except checks.CheckConflict as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
        except checks.UnknownDrift as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from None
        audit(
            session,
            user,
            "access.persona_checks.accepted",
            "project",
            project_id,
            {"fingerprint": body.fingerprint, "accepted": accepted},
        )
        session.commit()
        return checks.state_json(session, project_id)


@router.put(
    "/projects/{project_id}/personas/{persona_id}/expectations", status_code=status.HTTP_200_OK
)
def set_persona_expectations(
    project_id: uuid.UUID,
    persona_id: uuid.UUID,
    body: ExpectationsBody,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Replace what this persona must or must not open, then check every persona again."""
    actor = accountable_actor(user)
    with get_session() as session:
        project = load_project(session, project_id, user)
        row = personas.get_persona(session, project, persona_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Persona not found")
        try:
            parsed = parse_expectations(
                item.model_dump(exclude_none=True) for item in body.expectations
            )
        except ExpectationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from None
        row.expectations = [expectation.as_json() for expectation in parsed]
        row.updated_at = utcnow()
        session.add(row)
        audit(
            session,
            user,
            "access.persona.expectations_updated",
            "access_persona",
            row.id,
            {"project_id": str(project_id), "name": row.name, "expectations": row.expectations},
        )
        checks.enqueue(session, project_id, "expectations_changed", actor.user_id)
        session.commit()
        session.refresh(row)
        persona = personas.as_json(session, project, row)
    kick_access_governance()
    return persona


__all__ = ["router"]
