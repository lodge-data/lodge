"""Classification and grant rules, with previews and application progress."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.api.admin_access.common import (
    accountable_actor,
    audit,
    require_access_observer,
    require_access_operator,
    require_project,
    translate,
)
from backend.api.auth.tenant_capabilities import has_tenant_capability, require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.assets import all_kinds, get_kind
from backend.modules.library.items import asset_names
from backend.modules.permissions.data_access import rule_store, work
from backend.modules.permissions.data_access.authority import needs_of, require
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)
from backend.modules.permissions.data_access.rule_store import RuleError, StoredRule
from backend.workers.access_governance import kick_access_governance

router = APIRouter()


class RuleCreate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    definition: dict[str, Any]


class RuleUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    enabled: bool | None = None
    definition: dict[str, Any] | None = None


class PreviewRequest(BaseModel):
    model_config = {"extra": "forbid"}

    definition: dict[str, Any]
    rule_id: uuid.UUID | None = None


def _rule(
    stored: StoredRule,
    latest_job: dict[str, Any] | None = None,
    shared_item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": stored.id,
        "kind": stored.kind,
        "name": stored.name,
        "enabled": stored.enabled,
        "definition": rule_store.definition_of(stored.rule),
        "managed_for": stored.managed_for,
        "version": stored.version,
        "applied_version": stored.applied_version,
        "updated_at": stored.updated_at,
        "application": latest_job,
        "shared_item": shared_item,
    }


def _latest_jobs(session: Any, project_id: uuid.UUID) -> dict[uuid.UUID, dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT DISTINCT ON (rule_id) rule_id, id, kind, status, processed, error, "
            "created_at, finished_at FROM access_work WHERE project_id = :project "
            "AND kind IN ('rule_apply', 'rule_remove') ORDER BY rule_id, created_at DESC"
        ),
        {"project": project_id},
    ).mappings()
    return {row["rule_id"]: dict(row) for row in rows}


def _kind_label(kind: str, registered: set[str]) -> str:
    if kind in registered:
        return get_kind(kind).display_name
    # A kind retired from the registry still names its rule's group.
    return kind.replace("_", " ").capitalize()


def _shared_items(session: Any, project_id: uuid.UUID) -> dict[uuid.UUID, dict[str, Any]]:
    """The item each sharing rule opens, keyed by rule id.

    The name is read through the caller's row policies, so an item the caller
    cannot open keeps its kind and id but no name.
    """
    rows = session.execute(
        text(
            "SELECT rule_id, asset_kind, asset_id FROM public.lodge_access_sharing_rule_items(:p)"
        ),
        {"p": project_id},
    ).all()
    registered = {module.kind.value for module in all_kinds()}
    names = asset_names(
        session, ((kind, asset_id) for _, kind, asset_id in rows if kind in registered)
    )
    return {
        rule_id: {
            "kind": kind,
            "kind_label": _kind_label(kind, registered),
            "id": asset_id,
            "name": names.get((kind, asset_id)),
        }
        for rule_id, kind, asset_id in rows
    }


@router.get("/projects/{project_id}/rules", status_code=status.HTTP_200_OK)
def list_rules(
    project_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        jobs = _latest_jobs(session, project_id)
        shared = _shared_items(session, project_id)
        return {
            "rules": [
                _rule(stored, jobs.get(stored.id), shared.get(stored.id))
                for stored in rule_store.list_rules(session, project_id)
            ]
        }


@router.post("/projects/{project_id}/rules", status_code=status.HTTP_201_CREATED)
def create_rule(
    project_id: uuid.UUID,
    body: RuleCreate,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            stored = rule_store.create_rule(
                session,
                project_id,
                actor,
                name=body.name,
                rule=rule_store.parse_rule(body.definition),
                enabled=body.enabled,
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.rule.created",
            "access_rule",
            stored.id,
            {"project_id": str(project_id), "kind": stored.kind, "name": stored.name},
        )
        session.commit()
    kick_access_governance()
    return _rule(stored)


@router.get("/projects/{project_id}/rules/{rule_id}", status_code=status.HTTP_200_OK)
def get_rule(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        try:
            stored = rule_store.get_rule(session, project_id, rule_id)
        except RuleError as exc:
            raise translate(exc) from exc
        return _rule(stored, _latest_jobs(session, project_id).get(rule_id))


@router.put("/projects/{project_id}/rules/{rule_id}", status_code=status.HTTP_200_OK)
def update_rule(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: RuleUpdate,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            if (rule_store.get_rule(session, project_id, rule_id).managed_for or "").startswith(
                "direct:"
            ):
                raise RuleError("Change managed grants from the People page")
            stored = rule_store.update_rule(
                session,
                project_id,
                actor,
                rule_id,
                expected_version=body.expected_version,
                name=body.name,
                enabled=body.enabled,
                rule=rule_store.parse_rule(body.definition) if body.definition else None,
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.rule.updated",
            "access_rule",
            rule_id,
            {"project_id": str(project_id), "version": stored.version, "enabled": stored.enabled},
        )
        session.commit()
    kick_access_governance()
    return _rule(stored)


@router.delete("/projects/{project_id}/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> None:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            if (rule_store.get_rule(session, project_id, rule_id).managed_for or "").startswith(
                "direct:"
            ):
                raise RuleError("Remove managed grants from the People page")
            rule_store.delete_rule(session, project_id, actor, rule_id)
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.rule.deleted",
            "access_rule",
            rule_id,
            {"project_id": str(project_id)},
        )
        session.commit()
    kick_access_governance()


@router.post("/projects/{project_id}/rules/preview", status_code=status.HTTP_202_ACCEPTED)
def preview_rule(
    project_id: uuid.UUID,
    body: PreviewRequest,
    user: AuthUser = Depends(require_tenant_capability("access.check")),
) -> dict[str, Any]:
    """Queue a preview of what the rule would change. Nothing is saved or applied."""
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            rule = rule_store.parse_rule(body.definition)
            rule_store.validate_rule(session, project_id, rule)
        except RuleError as exc:
            raise translate(exc) from exc
        job_id = work.enqueue_job(
            session,
            project_id,
            "rule_preview",
            {
                "rule": rule_store.definition_of(rule),
                "rule_id": str(body.rule_id) if body.rule_id else None,
            },
            actor.user_id,
        )
        session.commit()
    kick_access_governance()
    return {"job_id": job_id}


@router.get("/projects/{project_id}/jobs/{job_id}", status_code=status.HTTP_200_OK)
def get_job(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    _user: AuthUser = Depends(require_access_observer),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        job = work.get_job(session, project_id, job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        capability = (
            "access.check"
            if job["kind"] in ("rule_preview", "check_access")
            else "access.rules.read"
        )
        if not has_tenant_capability(_user, capability):
            raise HTTPException(
                status_code=403, detail=f"This action requires the {capability} capability"
            )
        return job


@router.get("/projects/{project_id}/jobs", status_code=status.HTTP_200_OK)
def list_jobs(
    project_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        return work.list_jobs(session, project_id, limit=limit, offset=offset)


@router.post("/projects/{project_id}/jobs/{job_id}/retry", status_code=status.HTTP_202_ACCEPTED)
def retry_job(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="jobs",
            targets=[str(job_id)],
        )
        if not work.retry(session, project_id, job_id):
            raise HTTPException(
                status_code=409, detail="Only failed or cancelled work can be retried"
            )
        audit(
            session,
            user,
            "access.job.retried",
            "access_job",
            job_id,
            {"project_id": str(project_id)},
        )
        session.commit()
    kick_access_governance()
    return {"status": "queued"}


@router.post("/projects/{project_id}/jobs/{job_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel_job(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_access_operator),
) -> dict[str, Any]:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        job = work.get_job(session, project_id, job_id)
        capability = (
            "access.check"
            if job and job["kind"] in ("rule_preview", "check_access")
            else "access.rules.write"
        )
        if not has_tenant_capability(user, capability):
            raise HTTPException(
                status_code=403, detail=f"This action requires the {capability} capability"
            )
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="jobs",
            targets=[str(job_id)],
        )
        if not work.cancel(session, project_id, job_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="This job already finished"
            )
        audit(
            session,
            user,
            "access.job.cancelled",
            "access_job",
            job_id,
            {"project_id": str(project_id)},
        )
        session.commit()
    return {"status": "cancelling"}


@router.post("/projects/{project_id}/rules/{rule_id}/apply", status_code=status.HTTP_202_ACCEPTED)
def reapply_rule(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            stored = rule_store.get_rule(session, project_id, rule_id)
            require(session, project_id, actor, needs_of(session, project_id, stored.rule))
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        authorize_configuration_write(
            session, project_id, actor.user_id, operation="rules", targets=[str(rule_id)]
        )
        job_id = work.enqueue_rule_change(
            session,
            project_id,
            rule_id,
            "rule_apply" if stored.enabled else "rule_remove",
            actor.user_id,
            stored.kind,
        )
        audit(
            session,
            user,
            "access.rule.reapplied",
            "access_rule",
            rule_id,
            {"project_id": str(project_id), "version": stored.version},
        )
        session.commit()
    kick_access_governance()
    return {"job_id": job_id}


__all__ = ["router", "Query"]
