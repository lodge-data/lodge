"""Versioned benchmark definitions and explicit declassification approval."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from backend.api.admin_access.common import accountable_actor, audit, require_project, translate
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access import aggregate_store
from backend.modules.permissions.data_access.aggregate_rules import AggregateReleaseDefinition
from backend.modules.permissions.data_access.rule_store import RuleConflict, RuleError

router = APIRouter()


class BenchmarkSave(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=200)
    definition: AggregateReleaseDefinition
    expected_version: int | None = Field(default=None, ge=1)


class BenchmarkVersion(BaseModel):
    model_config = {"extra": "forbid"}
    expected_version: int = Field(ge=1)


@router.get("/projects/{project_id}/benchmarks")
def list_benchmarks(
    project_id: uuid.UUID, _user: AuthUser = Depends(require_tenant_capability("access.rules.read"))
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        return {
            "rules": aggregate_store.list_benchmarks(session, project_id),
            "disclosure_policy": aggregate_store.disclosure_policy(session, project_id),
        }


@router.post("/projects/{project_id}/benchmarks", status_code=status.HTTP_201_CREATED)
def create_benchmark(
    project_id: uuid.UUID,
    body: BenchmarkSave,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            saved = aggregate_store.save_benchmark(
                session, project_id, actor, name=body.name, definition=body.definition
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        except IntegrityError as exc:
            raise translate(RuleConflict("A benchmark with this name already exists")) from exc
        audit(
            session,
            user,
            "access.benchmark.created",
            "access_benchmark",
            saved["id"],
            {"project_id": str(project_id), "version": saved["current_version"]},
        )
        session.commit()
        return saved


@router.put("/projects/{project_id}/benchmarks/{rule_id}")
def update_benchmark(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: BenchmarkSave,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            saved = aggregate_store.save_benchmark(
                session,
                project_id,
                actor,
                name=body.name,
                definition=body.definition,
                rule_id=rule_id,
                expected_version=body.expected_version,
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        except IntegrityError as exc:
            raise translate(RuleConflict("A benchmark with this name already exists")) from exc
        audit(
            session,
            user,
            "access.benchmark.updated",
            "access_benchmark",
            rule_id,
            {"project_id": str(project_id), "version": saved["current_version"]},
        )
        session.commit()
        return saved


@router.post("/projects/{project_id}/benchmarks/{rule_id}/approve")
def approve_benchmark(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: BenchmarkVersion,
    user: AuthUser = Depends(require_tenant_capability("access.benchmarks.approve")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            job = aggregate_store.request_benchmark_approval(
                session, project_id, actor, rule_id, body.expected_version
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.benchmark.approval_requested",
            "access_benchmark",
            rule_id,
            {"project_id": str(project_id), "version": body.expected_version},
        )
        session.commit()
        return job.model_dump(mode="json")


@router.post(
    "/projects/{project_id}/benchmarks/{rule_id}/revoke", status_code=status.HTTP_204_NO_CONTENT
)
def revoke_benchmark(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: BenchmarkVersion,
    user: AuthUser = Depends(require_tenant_capability("access.benchmarks.approve")),
) -> None:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            aggregate_store.revoke_benchmark(
                session, project_id, actor, rule_id, body.expected_version
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.benchmark.revoked",
            "access_benchmark",
            rule_id,
            {"project_id": str(project_id), "version": body.expected_version},
        )
        session.commit()
