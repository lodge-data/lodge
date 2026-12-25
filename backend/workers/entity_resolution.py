"""Dramatiq actor for queued entity-resolution runs.

The admin API creates the run row with status ``queued`` and enqueues one
message per run; this actor executes the canonical resolution pipeline against
that row in the worker process, streaming live stage progress into the run's
``progress`` column through short side-session writes. Failures are persisted
on the run row (status ``failed`` + ``error_text``) by the pipeline itself, so
the actor lets exceptions propagate for dramatiq's own failure logging.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import dramatiq
from sqlmodel import Session

logger = logging.getLogger(__name__)


# 24h ceiling: scoring a large corpus pair-by-pair through the LLM judge can
# take hours. A recycled worker leaves the run row status running with stale
# progress; the failure is visible on the run card rather than silent.
@dramatiq.actor(
    queue_name="entity_resolution",
    max_retries=0,
    time_limit=86_400_000,
    notify_shutdown=True,
)
def run_entity_resolution_actor(
    run_id: str,
    project_branch_id: str | None = None,
    recovery_reservation_token: str | None = None,
) -> None:
    """Execute one queued entity-resolution run in the worker process."""
    try:
        parsed_run_id = uuid.UUID(run_id)
    except ValueError:
        logger.warning("Invalid entity resolution message run_id=%r", run_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
        promote_after_resolution_run,
    )
    from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
        execute_queued_resolution_run,
    )
    from backend.modules.ontology.identity_resolution.runs.run_leases import (
        ResolutionRunLeaseLost,
        claim_resolution_run,
        handoff_interrupted_resolution_run,
        maintain_resolution_run_lease,
        release_resolution_run_lease,
    )

    runtime.refresh_settings_overrides()
    try:
        parsed_project_branch_id = resolve_project_branch_argument(project_branch_id)
    except ValueError:
        logger.warning("Invalid resolution project_branch_id=%r", project_branch_id)
        return
    try:
        parsed_recovery_token = (
            uuid.UUID(recovery_reservation_token) if recovery_reservation_token else None
        )
    except ValueError:
        logger.warning(
            "Invalid resolution recovery reservation token=%r",
            recovery_reservation_token,
        )
        return

    @contextmanager
    def scoped_session() -> Iterator[Session]:
        with selected_branch_scope(parsed_project_branch_id):
            with runtime.get_session() as scoped:
                yield scoped

    lease_token = uuid.uuid4()
    with selected_branch_scope(parsed_project_branch_id):
        with runtime.get_session() as session:
            claimed = claim_resolution_run(
                session,
                run_id=parsed_run_id,
                lease_token=lease_token,
                recovery_reservation_token=parsed_recovery_token,
            )
        if claimed is None:
            logger.info(
                "resolution run %s already has a live worker or is terminal",
                parsed_run_id,
            )
            return
        try:
            with maintain_resolution_run_lease(
                session_factory=scoped_session,
                run_id=parsed_run_id,
                lease_token=lease_token,
            ):
                with runtime.get_session() as session:
                    execute_queued_resolution_run(
                        session,
                        run_id=parsed_run_id,
                        # Progress and checkpoints use short sessions so they survive
                        # a crash that rolls back the current graph pass.
                        progress_session_factory=scoped_session,
                        lease_token=lease_token,
                    )
        except BaseException as exc:
            from dramatiq.middleware import Interrupt

            if not isinstance(exc, Interrupt):
                raise
            logger.warning(
                "resolution run %s interrupted: %s",
                parsed_run_id,
                type(exc).__name__,
            )
            try:
                # Separate from the rolled-back work transaction. The run
                # transition and lease deletion commit together.
                with runtime.get_session() as session:
                    handoff_interrupted_resolution_run(
                        session,
                        run_id=parsed_run_id,
                        lease_token=lease_token,
                    )
                    session.commit()
            except ResolutionRunLeaseLost:
                logger.warning(
                    "resolution run %s interruption handoff lost its lease",
                    parsed_run_id,
                )
            except Exception:  # noqa: BLE001 - stale-lease recovery remains available
                logger.exception(
                    "resolution run %s interruption handoff failed; "
                    "lease recovery remains active",
                    parsed_run_id,
                )
            raise
        finally:
            with runtime.get_session() as session:
                release_resolution_run_lease(
                    session,
                    run_id=parsed_run_id,
                    lease_token=lease_token,
                )
            # Entities a source refresh wrote while this run was reading its
            # candidates wait in a pending follow-up; start it now.
            promote_after_resolution_run(
                runtime.get_session,
                run_id=parsed_run_id,
                project_branch_id=parsed_project_branch_id,
            )


def enqueue_entity_resolution_run(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None = None,
    recovery_reservation_token: uuid.UUID | None = None,
) -> None:
    """Queue one resolution run for worker execution. Called on run create."""
    if project_branch_id is None:
        from backend.core.ontology.branch_scope import current_project_branch_id

        project_branch_id = current_project_branch_id()
    run_entity_resolution_actor.send(
        str(run_id),
        str(project_branch_id) if project_branch_id is not None else None,
        str(recovery_reservation_token) if recovery_reservation_token is not None else None,
    )


__all__ = ["enqueue_entity_resolution_run", "run_entity_resolution_actor"]
