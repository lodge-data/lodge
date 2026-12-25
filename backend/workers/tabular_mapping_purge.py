"""Worker for previewing and purging one retired tabular ontology mapping.

The actor is the shared lifecycle's four-step shape: claim, commit, work under
a timer-renewed lease, terminalize fenced. Every write to the run row goes
through ``backend.core.runtime``, so a
second worker cannot be put on a live purge and a zombie cannot stamp
``completed`` over a run somebody else owns.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

import dramatiq

if TYPE_CHECKING:
    # Type-only: the worker keeps its heavy imports inside the actor so a
    # dramatiq process pays for them once it has work, not at module load.
    from backend.core.runtime import RunLeaseHandle

logger = logging.getLogger(__name__)


def _parse_optional_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    return uuid.UUID(value)


@dramatiq.actor(
    queue_name="tabular_materialization",
    max_retries=0,
    time_limit=21_600_000,
    notify_shutdown=True,
)
def run_tabular_mapping_purge_actor(
    run_id: str,
    project_branch_id: str | None = None,
    lease_token: str | None = None,
) -> None:
    """Execute a durable purge run outside the request/agent turn.

    Current dispatches carry no token and the actor claims execution.
    ``lease_token`` only supports messages published by the pre-upgrade
    recovery path during a rolling deploy; the actor adopts that named legacy
    lease and refuses it once the lease is no longer current.
    """

    try:
        parsed_run_id = uuid.UUID(run_id)
    except ValueError:
        logger.warning("Invalid tabular mapping purge run_id=%r", run_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.runtime import Refused, run_lease
    from backend.core.runtime.actor import guard_run
    from backend.modules.ontology.tabular_mapping.purge_runs import (
        MAPPING_PURGE_RUN_KIND,
        MappingPurgeCancelled,
        cancel_mapping_purge_run,
        claim_mapping_purge_run,
        start_mapping_purge_stage,
    )

    runtime.refresh_settings_overrides()
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    try:
        parsed_project_branch_id = resolve_project_branch_argument(project_branch_id)
    except ValueError:
        logger.warning("Invalid purge project_branch_id=%r", project_branch_id)
        return
    try:
        parsed_lease_token = _parse_optional_uuid(lease_token)
    except ValueError:
        logger.warning("Invalid purge lease_token=%r for run %s", lease_token, parsed_run_id)
        return

    from backend.core.ontology.branch_scope import selected_branch_scope

    with selected_branch_scope(parsed_project_branch_id):
        with runtime.get_session() as session:
            claim = claim_mapping_purge_run(
                session,
                run_id=parsed_run_id,
                lease_token=parsed_lease_token,
            )
            if isinstance(claim, Refused):
                # Committed so the refusal reason is durable: a purge starved
                # behind a live materialization now says so on its own row,
                # instead of sitting at queued with an empty progress blob and
                # no error, indistinguishable from a lost queue message.
                session.commit()
                logger.info(
                    "tabular mapping purge run %s not claimed: %s",
                    parsed_run_id,
                    claim.reason,
                )
                return
            start_mapping_purge_stage(session, run_id=parsed_run_id, lease_token=claim.lease_token)
            session.commit()

        token = claim.lease_token

        def work() -> None:
            # The lease is renewed by a timer from here, on its own
            # connection, whether or not the purge reports anything. A worker
            # alive inside one long DELETE used to starve its own lease and
            # get a second worker dispatched onto its rows.
            with run_lease(MAPPING_PURGE_RUN_KIND, parsed_run_id, lease_token=token) as lease:
                execute_mapping_purge(run_id=parsed_run_id, lease=lease, lease_token=token)

        def on_cancelled(exc: BaseException) -> None:
            with runtime.get_session() as session:
                cancel_mapping_purge_run(session, run_id=parsed_run_id, lease_token=token)
                session.commit()

        try:
            guard_run(
                run_id=parsed_run_id,
                lease_token=token,
                label="tabular mapping purge run",
                work=work,
                record_failure=_record_failure,
                cancelled_exception=MappingPurgeCancelled,
                on_cancelled=on_cancelled,
            )
        finally:
            # The purge's terminal state is committed (or its lease is gone):
            # hand its tenant's admission to whoever waited for it, rather
            # than leaving them to reservation expiry.
            from backend.modules.ontology.projection.materialization_admission_handoff import (
                offer_after_purge,
            )

            offer_after_purge(runtime.get_session, purge_run_id=parsed_run_id)


def execute_mapping_purge(
    *,
    run_id: uuid.UUID,
    lease: RunLeaseHandle,
    lease_token: uuid.UUID,
) -> None:
    """Run one claimed purge under bounded statements, reporting every stage.

    Still one transaction, so a purge either lands whole or not at all. What
    is new is that its statements and lock waits are bounded, so a runaway
    DELETE cannot hold row locks for a long time and freeze every other writer
    while it does, and that every stage is a checkpoint where the lease, the
    deadline and the operator's cancellation are all checked.
    """

    import backend.workers.runtime as runtime
    from backend.core.ontology.branch_scope import visible_scoped_row_or_none
    from backend.core.ontology.purge.mapping import purge_tabular_mapping_outputs
    from backend.core.ontology.purge.mapping_links import purge_tabular_mapping_links
    from backend.core.ops.drain_lease import hold_drain_lease
    from backend.core.runtime import bounded_session
    from backend.core.runtime.sessions import progress_session
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.models.tables.tabular_ontology_purge import TabularOntologyMappingPurgeRun
    from backend.modules.ontology.tabular_mapping.purge_preview import (
        assert_reviewed_mapping_purge_preview_current,
    )
    from backend.modules.ontology.tabular_mapping.purge_runs import (
        MAPPING_PURGE_RUN_KIND,
        assert_mapping_purge_not_cancelled,
        complete_mapping_purge_run,
        record_mapping_purge_progress,
    )

    with bounded_session(MAPPING_PURGE_RUN_KIND, session_factory=runtime.get_session) as session:
        run = session.get(TabularOntologyMappingPurgeRun, run_id)
        if run is None:
            raise ValueError("The purge run record no longer exists")
        dry_run = run.dry_run
        scope = run.scope
        tenant_id = run.tenant_id
        # Resolved through the overlay, not by primary key: once this branch has
        # edited the mapping, the run still carries Main's id, and a raw get
        # would miss the branch's working copy and report the mapping deleted.
        mapping = visible_scoped_row_or_none(session, TabularOntologyMapping, run.mapping_id)
        if mapping is None:
            raise ValueError("The mapping definition is not visible in this project branch")
        if mapping.project_id != run.project_id:
            raise ValueError("The mapping no longer belongs to this project")
        if not dry_run and mapping.status not in {"retired", "superseded", "purged"}:
            raise ValueError("The mapping must still be inactive when purge begins")
        if not dry_run:
            if run.preview_run_id is None:
                raise ValueError("The destructive purge has no reviewed preview")
            assert_reviewed_mapping_purge_preview_current(
                session,
                mapping=mapping,
                preview_run_id=run.preview_run_id,
                scope=scope,
            )

        def progress(stage: str, counts: dict[str, int]) -> None:
            lease.check()
            assert_mapping_purge_not_cancelled(session, run_id=run_id)
            record_mapping_purge_progress(
                run_id=run_id,
                lease_token=lease_token,
                stage=stage,
                dry_run=dry_run,
                scope=scope,
                counts=counts or None,
                # The reserved progress pool. The work session above holds
                # the worker pool's connection for the whole purge, and the
                # materialization lane sizes that pool at one with no
                # overflow, so a second checkout there waits thirty seconds
                # and fails ("QueuePool limit of size 1 overflow 0 reached").
                session_factory=progress_session,
            )

        lease_kind = "purge-preview" if dry_run else "purge"
        purge = purge_tabular_mapping_links if scope == "links" else purge_tabular_mapping_outputs
        with hold_drain_lease(lease_kind, label=f"mapping={mapping.id} scope={scope}"):
            stats = purge(
                session,
                mapping=mapping,
                tenant_id=tenant_id,
                actor_id=run.requested_by,
                dry_run=dry_run,
                progress_callback=progress,
            )
            lease.check()
            lease.prepare_terminalization()
            complete_mapping_purge_run(
                session,
                run_id=run_id,
                lease_token=lease_token,
                counts=stats.to_payload(),
                dry_run=dry_run,
                scope=scope,
            )
            session.commit()


def _record_failure(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str | None = None,
) -> None:
    """Record why this run ended, on a session of its own.

    The work session is rolled back by the time we get here, so the reason
    needs a fresh one. Its own try/except because a run that dies and then
    cannot say why is the exact state this change exists to eliminate, and
    losing the reason must not also lose the original exception.
    """

    import backend.workers.runtime as runtime
    from backend.core.runtime import FAILURE_ERROR, RunLeaseLost
    from backend.modules.ontology.tabular_mapping.purge_runs import fail_mapping_purge_run

    try:
        with runtime.get_session() as session:
            fail_mapping_purge_run(
                session,
                run_id=run_id,
                lease_token=lease_token,
                message=message,
                failure_kind=failure_kind or FAILURE_ERROR,
            )
            session.commit()
    except RunLeaseLost:
        logger.warning(
            "tabular mapping purge run %s could not record its failure: the lease moved on",
            run_id,
        )
    except Exception:  # noqa: BLE001
        logger.exception("tabular mapping purge run %s could not record terminal state", run_id)


def enqueue_tabular_mapping_purge_run(run_id: str) -> None:
    """Queue one purge with the selected branch stamped in the message."""

    run_tabular_mapping_purge_actor.send(run_id)


__all__ = [
    "enqueue_tabular_mapping_purge_run",
    "execute_mapping_purge",
    "run_tabular_mapping_purge_actor",
]
