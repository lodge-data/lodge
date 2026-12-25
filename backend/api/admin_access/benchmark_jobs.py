"""Worker-backed benchmark approval and publication controls."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query

from backend.api.admin_access.benchmarks import BenchmarkVersion
from backend.api.admin_access.common import accountable_actor, audit, require_project, translate
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access.rule_store import RuleError

router = APIRouter()


@router.get("/projects/{project_id}/benchmarks/{rule_id}/releases")
def list_benchmark_jobs(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access import aggregate_jobs

    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            jobs = aggregate_jobs.list_jobs(
                session, project_id, rule_id, actor.user_id, limit=limit, offset=offset
            )
            total = aggregate_jobs.count_jobs(session, project_id, rule_id, actor.user_id)
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        return {"jobs": [job.model_dump(mode="json") for job in jobs], "total": total}


@router.post("/projects/{project_id}/benchmarks/{rule_id}/releases")
def publish_benchmark(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: BenchmarkVersion,
    user: AuthUser = Depends(require_tenant_capability("access.benchmarks.approve")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.aggregate_jobs import enqueue_release

    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            job = enqueue_release(
                session, project_id, rule_id, body.expected_version, actor.user_id
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.benchmark.publication_requested",
            "access_benchmark",
            rule_id,
            {
                "project_id": str(project_id),
                "version": body.expected_version,
                "job_id": str(job.id),
            },
        )
        session.commit()
        return job.model_dump(mode="json")


@router.get("/projects/{project_id}/benchmarks/{rule_id}/releases/{job_id}")
def get_benchmark_job(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.aggregate_jobs import get_job

    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            return get_job(session, project_id, rule_id, job_id, actor.user_id).model_dump(
                mode="json"
            )
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc


@router.post("/projects/{project_id}/benchmarks/{rule_id}/releases/{job_id}/cancel")
def cancel_benchmark_job(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.benchmarks.approve")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.aggregate_jobs import cancel_job

    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            job = cancel_job(session, project_id, rule_id, job_id, actor.user_id)
        except (RuleError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.benchmark.job_cancel_requested",
            "access_benchmark",
            rule_id,
            {"project_id": str(project_id), "job_id": str(job_id)},
        )
        session.commit()
        return job.model_dump(mode="json")
