"""Exercise preview ownership, progress and cancellation through the worker."""

from __future__ import annotations

import os
import threading
import uuid
from contextvars import copy_context
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.base import utcnow
from backend.models.function_previews import FunctionPreviewRun
from backend.models.projects.projects import Project
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.workers import (
    access_context,
    function_previews,
    lifecycle_database,
    runtime,
    system_database,
)


@pytest.mark.parametrize("cancel", [False, True])
def test_function_preview_worker_finishes_or_honours_cancellation(
    engine, owner_engine, monkeypatch, cancel
):
    from backend.modules.managed_pipelines import function_runtime

    user = User(
        email=f"preview-{uuid.uuid4()}@test.local",
        display_name="Preview",
        is_admin=True,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )
    project = Project(name="Preview worker", owner_id=user.id, tenant_id=user.tenant_id)
    function = Function(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Preview",
        source_code="def run(context):\n    return {'outputs': []}\n",
        package_requirements=["scipy"],
        created_by=user.id,
    )
    job = FunctionPreviewRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        function_id=function.id,
        requested_by=user.id,
        source_code=function.source_code,
        function_snapshot=function.model_dump(mode="json"),
        settings={},
        inputs=[],
        deadline_at=utcnow() + timedelta(minutes=15),
    )
    job_id = job.id
    with Session(owner_engine) as session:
        for item in (user, project, function, job):
            session.add(item)
            session.flush()
        session.commit()

    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(system_database, "get_system_engine", lambda: owner_engine)
    monkeypatch.setattr(lifecycle_database, "lifecycle_engine", lambda _kind: owner_engine)
    monkeypatch.setattr(runtime, "_engine", engine)
    entered = threading.Event()

    def preview(_session, *, cancel_event, packages_ready, **_kwargs):
        packages_ready()
        entered.set()
        if cancel:
            assert cancel_event.wait(5), "worker did not observe cancellation"
            raise ValueError("cancelled")
        return {"outputs": []}

    monkeypatch.setattr(function_runtime, "preview_function_source", preview)
    with principal_scope(None), access_context.scheduler_access_scope():
        context = copy_context()
        thread = threading.Thread(target=context.run, args=(function_previews._execute, job_id))
        thread.start()
        assert entered.wait(10), "preview worker did not reach execution"
        if cancel:
            with Session(owner_engine) as session:
                current = session.get(FunctionPreviewRun, job_id)
                current.cancel_requested_at = utcnow()
                session.add(current)
                session.commit()
        thread.join(timeout=10)
        assert not thread.is_alive()
    with Session(owner_engine) as session:
        current = session.get(FunctionPreviewRun, job_id)
        assert current.status == ("cancelled" if cancel else "succeeded"), current.error
        if not cancel:
            assert current.result == {"outputs": []}
