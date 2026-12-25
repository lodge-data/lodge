"""Execute and recover cancellable function preview runs."""

from __future__ import annotations

import logging
import threading
import uuid
from contextlib import contextmanager
from contextvars import copy_context

import dramatiq

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.runtime import (
    Claimed,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    lock_run_for_commit,
    report_progress,
    run_lease,
)
from backend.core.runtime.sessions import progress_session
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.function_previews import FunctionPreviewRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.function_preview_run_kind import (
    FUNCTION_PREVIEW_RUN_KIND as KIND,
)
from backend.workers.runtime import get_session

logger = logging.getLogger(__name__)


@contextmanager
def _watch_cancellation(run_id, lease):
    stopped = threading.Event()
    cancelled = threading.Event()
    context = copy_context()

    def watch():
        while not stopped.is_set():
            try:
                lease.check()
                with get_session() as session:
                    row = session.get(FunctionPreviewRun, run_id)
                    if row is None or row.cancel_requested_at is not None:
                        cancelled.set()
                        return
            except Exception:
                logger.exception("Could not check function preview cancellation: %s", run_id)
                cancelled.set()
                return
            stopped.wait(0.25)

    thread = threading.Thread(target=context.run, args=(watch,), daemon=True)
    thread.start()
    try:
        yield cancelled
    finally:
        stopped.set()
        thread.join(timeout=2)


def _execute(run_id: uuid.UUID) -> None:
    from backend.core.authz.capabilities import Capability
    from backend.core.authz.resolver import resolve_project_authz
    from backend.core.runtime import RunLeaseLost
    from backend.modules.managed_pipelines.errors import (
        ManagedPipelineConflictError,
        ManagedPipelineValidationError,
    )
    from backend.modules.managed_pipelines.function_runtime import preview_function_source
    from backend.modules.permissions import resolve_tenant_capabilities
    from backend.modules.permissions.data_access.record_admission import assert_governed
    from backend.workers.access_context import require_system_access

    require_system_access()
    with get_session() as session:
        claim = claim_run(session, KIND, run_id)
        session.commit()
    if not isinstance(claim, Claimed):
        return
    with run_lease(KIND, run_id, lease_token=claim.lease_token) as lease:
        try:
            with get_session() as session:
                job = session.get(FunctionPreviewRun, run_id)
                if job is None:
                    raise ValueError("Preview is unavailable")
                actor = session.get(User, job.requested_by)
                authz = (
                    resolve_project_authz(session, job.project_id, actor)
                    if actor and actor.is_active
                    else None
                )
                tenant_allowed = bool(
                    actor
                    and (
                        actor.is_admin
                        or Capability.TENANT_ONTOLOGY_MANAGE
                        in resolve_tenant_capabilities(
                            session,
                            tenant_id=job.tenant_id,
                            user_id=actor.id,
                            principal_kind="user",
                        )
                    )
                )
                if (
                    authz is None
                    or not tenant_allowed
                    or not authz.can(Capability.PIPELINE_READ)
                ):
                    raise ValueError(
                        "The requesting user no longer has access to this function"
                    )
                tenant_id, project_id, actor_id = (
                    job.tenant_id,
                    job.project_id,
                    job.requested_by,
                )
                function_id, source = job.function_id, job.source_code
                snapshot, settings, inputs = job.function_snapshot, job.settings, job.inputs
            report_progress(
                KIND,
                run_id,
                lease_token=claim.lease_token,
                done=1,
                total=2,
                stage="Preparing packages and executing function",
                session_factory=progress_session,
                cancel_requested_field="cancel_requested_at",
            )
            system_context = copy_context()

            def packages_ready():
                lease.check()
                system_context.run(
                    report_progress,
                    KIND,
                    run_id,
                    lease_token=claim.lease_token,
                    done=2,
                    total=2,
                    stage="Executing function",
                    session_factory=progress_session,
                    cancel_requested_field="cancel_requested_at",
                )

            with _watch_cancellation(run_id, lease) as cancelled:
                with (
                    tenant_scope(tenant_id),
                    principal_scope(AccessPrincipal("user", str(actor_id))),
                    get_session() as session,
                ):
                    assert_governed(session)
                    project = session.get(Project, project_id)
                    current = session.get(Function, function_id)
                    if project is None or current is None or current.archived_at is not None:
                        raise ValueError("Function is unavailable")
                    function = Function.model_validate(snapshot)
                    if (
                        function.id != function_id
                        or function.project_id != project_id
                        or function.tenant_id != tenant_id
                    ):
                        raise ValueError("Function preview scope is invalid")
                    result = preview_function_source(
                        session,
                        project=project,
                        function=function,
                        source_code=source,
                        settings=settings,
                        inputs=inputs,
                        cancel_event=cancelled,
                        packages_ready=packages_ready,
                    )
            lease.check()
            with get_session() as session:
                lock_run_for_commit(session, KIND, run_id, claim.lease_token)
                job = session.get(FunctionPreviewRun, run_id, populate_existing=True)
                if job is None:
                    raise ValueError("Preview is unavailable")
                lease.prepare_terminalization()
                if job.cancel_requested_at is not None:
                    cancel_run(
                        session,
                        KIND,
                        run_id,
                        lease_token=claim.lease_token,
                        status="cancelled",
                        values={"phase": "Cancelled"},
                    )
                else:
                    complete_run(
                        session,
                        KIND,
                        run_id,
                        lease_token=claim.lease_token,
                        status="succeeded",
                        values={"phase": "Complete", "result": result},
                    )
                session.commit()
        except RunLeaseLost:
            raise
        except Exception as exc:
            logger.warning("Function preview %s failed (%s)", run_id, type(exc).__name__)
            lease.prepare_terminalization()
            with get_session() as session:
                lock_run_for_commit(session, KIND, run_id, claim.lease_token)
                job = session.get(FunctionPreviewRun, run_id, populate_existing=True)
                if job is not None and job.cancel_requested_at is not None:
                    cancel_run(
                        session,
                        KIND,
                        run_id,
                        lease_token=claim.lease_token,
                        status="cancelled",
                        values={"phase": "Cancelled"},
                    )
                else:
                    fail_run(
                        session,
                        KIND,
                        run_id,
                        lease_token=claim.lease_token,
                        error=(
                            str(exc)
                            if isinstance(
                                exc,
                                (
                                    ManagedPipelineConflictError,
                                    ManagedPipelineValidationError,
                                    ValueError,
                                ),
                            )
                            else (
                                "Preview could not be completed; "
                                "retry or contact an administrator."
                            )
                        ),
                        values={"phase": "Failed"},
                    )
                session.commit()


@dramatiq.actor(queue_name="managed_pipelines", max_retries=0, time_limit=1_080_000)
def run_function_preview(run_id: str, project_branch_id: str | None = None) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    branch_id = resolve_project_branch_argument(project_branch_id)
    with selected_branch_scope(branch_id):
        _execute(uuid.UUID(run_id))
