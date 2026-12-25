"""Resolve pipeline authority before opening its single governed execution transaction."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.pipelines import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.actor_access import resolve_run_actor
from backend.modules.managed_pipelines.runs.execution_fence import pipeline_execution_lock
from backend.modules.permissions.data_access.record_admission import assert_governed


@contextmanager
def pipeline_execution_session(run_id: uuid.UUID) -> Iterator[Session | None]:
    """Close the control connection before any node acquires locks or writes outputs."""
    from backend.workers.runtime import get_session

    with get_session() as control:
        run = control.get(ManagedPipelineRun, run_id)
        project = control.get(Project, run.project_id) if run is not None else None
        if run is None or project is None:
            yield None
            return
        tenant_id = run.tenant_id
        ambient_tenant = get_tenant_id()
        if ambient_tenant is not None and ambient_tenant != tenant_id:
            raise PermissionError("Queued pipeline tenant does not match its persisted run")
        actor_id = resolve_run_actor(control, project, run, datetime.now(timezone.utc))
        if actor_id is None:
            control.commit()
            yield None
            return
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(actor_id))):
        with get_session() as session:
            with pipeline_execution_lock(session, run_id) as acquired:
                if not acquired:
                    yield None
                    return
                assert_governed(session)
                yield session
