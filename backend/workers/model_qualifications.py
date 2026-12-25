"""Evaluate pinned qualification files under the original person's live authority."""

import logging
import uuid
from contextlib import contextmanager

import dramatiq

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.runtime import (
    Refused,
    RunCancellationRequested,
    RunLeaseLost,
    cancel_run,
    claim_run,
    fail_run,
    interruption_handoff_recorder,
    report_progress,
    run_lease,
)
from backend.core.runtime.actor import guard_run
from backend.core.runtime.sessions import progress_session
from backend.models.base import utcnow
from backend.models.modeling.qualification import ModelQualificationRun
from backend.modules.modeling.qualification_jobs import (
    capture_qualification_source,
    record_qualification_error,
    restore_qualification_actor,
    store_qualification_result,
)
from backend.modules.modeling.qualification_runtime import MODEL_QUALIFICATION_RUN_KIND as KIND

logger = logging.getLogger(__name__)


@dramatiq.actor(
    queue_name="background",
    max_retries=0,
    time_limit=KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_model_qualification(run_id: str) -> None:
    from backend.workers import runtime

    try:
        identifier = uuid.UUID(run_id)
    except ValueError:
        logger.warning("Rejected invalid qualification job identifier")
        return
    with selected_branch_scope(None), tenant_scope(None), principal_scope(None):
        with runtime.get_session() as session:
            from backend.modules.modeling.publication_access import publications_active

            if not publications_active(session):
                logger.info("Qualification execution awaits schema activation")
                return
            claim = claim_run(session, KIND, identifier)
            session.commit()
        if isinstance(claim, Refused):
            return
        token = claim.lease_token

        def work() -> None:
            with run_lease(KIND, identifier, lease_token=token) as lease:
                execute_qualification(identifier, token, lease)

        def cancel(_exc: BaseException) -> None:
            with runtime.get_session() as session:
                cancel_run(
                    session,
                    KIND,
                    identifier,
                    lease_token=token,
                    status="cancelled",
                    values={"stage": "cancelled"},
                )
                session.commit()

        guard_run(
            run_id=identifier,
            lease_token=token,
            label="model qualification",
            work=work,
            record_failure=_record_failure,
            record_interruption=interruption_handoff_recorder(
                runtime.get_session, KIND, label="model qualification"
            ),
            cancelled_exception=RunCancellationRequested,
            on_cancelled=cancel,
        )


def execute_qualification(identifier: uuid.UUID, token: uuid.UUID, lease) -> None:
    from backend.modules.modeling.publication_certification import EvidenceReference
    from backend.modules.modeling.publications import qualify_platform_model
    from backend.workers import runtime

    with runtime.get_session() as session:
        row = session.get(ModelQualificationRun, identifier)
        if row is None:
            raise RunLeaseLost("Qualification job no longer exists")
        actor = restore_qualification_actor(session, row)
        run = ModelQualificationRun(**row.model_dump())
        session.commit()
    done = run.work_units_done

    def checkpoint(stage: str, stage_done: int, total: int | None) -> None:
        nonlocal done
        lease.check()
        with runtime.get_session() as session:
            current = session.get(ModelQualificationRun, identifier)
            if current is None or current.lease_token != token:
                raise RunLeaseLost("Qualification lease changed")
            if current.cancel_requested_at is not None:
                raise RunCancellationRequested("Qualification cancelled by an operator")
            # A fresh SQL receipt check also resolves the actual current user.
            restore_qualification_actor(session, current)
        done += 1
        report_progress(
            KIND,
            identifier,
            lease_token=token,
            done=done,
            stage=stage,
            values={"stage_units_done": stage_done, "stage_units_total": total},
            session_factory=progress_session,
            cancel_requested_field="cancel_requested_at",
        )

    @contextmanager
    def reader():
        # System scope owns control state only. File/model reads use runtime RLS
        # as the sealed initiating person on a new governed connection.
        with (
            principal_scope(AccessPrincipal("user", actor.user_id)),
            tenant_scope(run.tenant_id),
            selected_branch_scope(None),
            runtime.get_session() as session,
        ):
            from backend.modules.permissions.data_access.record_admission import assert_governed

            assert_governed(session)
            yield session

    def source_guard(session, file_id: uuid.UUID, sha256: str) -> None:
        lease.check()
        capture_qualification_source(
            session,
            job_id=identifier,
            lease_token=token,
            actor=actor,
            file_id=file_id,
            sha256=sha256,
        )

    checkpoint("Starting qualification", 0, None)
    with runtime.get_session() as session:
        from backend.core.runtime import fenced_update

        fenced_update(session, KIND, identifier, token, {"started_at": run.started_at or utcnow()})
        session.commit()
    result = qualify_platform_model(
        reader,
        deployment_id=run.deployment_id,
        certification=EvidenceReference(
            file_id=run.certification_file_id, sha256=run.certification_sha256
        ),
        actor=actor,
        checkpoint=checkpoint,
        source_guard=source_guard,
    )
    checkpoint("Storing complete qualification", 0, None)
    with runtime.get_session() as session:
        store_qualification_result(session, run=run, lease_token=token, result=result)
        lease.prepare_terminalization()
        session.commit()


def _record_failure(
    *, run_id: uuid.UUID, lease_token: uuid.UUID, message: str, failure_kind: str | None = None
) -> None:
    from backend.core.runtime import FAILURE_ERROR
    from backend.workers import runtime

    with runtime.get_session() as session:
        kind = failure_kind or FAILURE_ERROR
        record_qualification_error(
            session, job_id=run_id, lease_token=lease_token, message=message, failure_kind=kind
        )
        fail_run(
            session,
            KIND,
            run_id,
            lease_token=lease_token,
            error=(
                "Qualification could not complete. Inspect protected error details before retrying."
            ),
            failure_kind=kind,
            values={"stage": "failed"},
        )
        session.commit()
