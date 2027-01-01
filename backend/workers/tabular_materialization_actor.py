"""Broker actor and lease lifecycle for tabular materialization runs."""

from __future__ import annotations

import logging
import uuid

import dramatiq

from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
)

logger = logging.getLogger(__name__)


def _parse_optional_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    return uuid.UUID(value)


@dramatiq.actor(
    queue_name="tabular_materialization",
    max_retries=0,
    time_limit=MATERIALIZATION_RUN_KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_tabular_materialization_actor(
    run_id: str,
    include_inferred_relationships: bool | None = None,
    project_branch_id: str | None = None,
    lease_token: str | None = None,
) -> None:
    """Claim and execute one queued materialization in the worker process."""

    _run_materialization(
        run_id, include_inferred_relationships, project_branch_id, lease_token, quick=False
    )


def _run_materialization(
    run_id: str,
    include_inferred_relationships: bool | None,
    project_branch_id: str | None,
    lease_token: str | None,
    *,
    quick: bool,
) -> None:
    try:
        parsed_run_id = uuid.UUID(run_id)
    except ValueError:
        logger.warning("Invalid materialization message run_id=%r", run_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.ontology.branch_scope import (
        current_project_branch_id,
        selected_branch_scope,
    )
    from backend.core.project_branches.runtime import (
        parse_project_branch_argument,
        resolve_project_branch_argument,
    )
    from backend.core.runtime import (
        FAILURE_ERROR,
        Refused,
        interruption_handoff_recorder,
    )
    from backend.core.runtime.actor import guard_run
    from backend.models.project_branches import ProjectBranch
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.modules.ontology.projection.async_runs import (
        RUN_KIND,
        MaterializationCancelled,
        cancel_run,
        check_cancellation,
        claim_materialization_run,
        fail_run,
        materialization_lease,
    )
    from backend.modules.ontology.projection.materialization_admission_handoff import (
        offer_next_admission_waiter,
    )
    from backend.modules.ontology.projection.materialization_run_kind import (
        offer_materialization_run,
    )

    runtime.refresh_settings_overrides()
    try:
        parsed_lease_token = _parse_optional_uuid(lease_token)
    except ValueError:
        logger.warning(
            "Invalid materialization lease_token=%r for run %s", lease_token, parsed_run_id
        )
        return

    from sqlmodel import select

    broker_project_branch_id = current_project_branch_id()
    with runtime.get_session() as session:
        persisted_run = session.exec(
            select(TabularOntologyMaterializationRun)
            .where(TabularOntologyMaterializationRun.id == parsed_run_id)
            .execution_options(include_all_project_branches=True)
        ).one_or_none()
        if persisted_run is None:
            logger.info("materialization run %s not found", parsed_run_id)
            return
        persisted_project_branch_id = persisted_run.project_branch_id
        if persisted_project_branch_id is not None:
            branch = session.exec(
                select(ProjectBranch.id)
                .where(ProjectBranch.id == persisted_project_branch_id)
                .where(ProjectBranch.project_id == persisted_run.project_id)
            ).one_or_none()
            if branch is None:
                logger.warning(
                    "materialization run %s has invalid project branch %s",
                    parsed_run_id,
                    persisted_project_branch_id,
                )
                return

    if broker_project_branch_id != persisted_project_branch_id:
        logger.warning(
            "materialization run %s rejected for stale broker branch %s; persisted branch is %s",
            parsed_run_id,
            broker_project_branch_id,
            persisted_project_branch_id,
        )
        return
    try:
        supplied_project_branch_id = parse_project_branch_argument(project_branch_id)
    except ValueError:
        logger.warning("Invalid materialization project_branch_id=%r", project_branch_id)
        return
    if project_branch_id is not None and supplied_project_branch_id != persisted_project_branch_id:
        logger.warning(
            "materialization run %s rejected for project branch %s; persisted branch is %s",
            parsed_run_id,
            supplied_project_branch_id,
            persisted_project_branch_id,
        )
        return

    with selected_branch_scope(persisted_project_branch_id):
        try:
            resolve_project_branch_argument(project_branch_id)
        except ValueError:
            logger.warning("Invalid materialization project_branch_id=%r", project_branch_id)
            return

        with runtime.get_session() as session:
            claim = claim_materialization_run(
                session,
                run_id=parsed_run_id,
                lease_token=parsed_lease_token,
                take_turns=not quick,
            )
            if isinstance(claim, Refused):
                session.commit()
                logger.info("materialization run %s not claimed: %s", parsed_run_id, claim.reason)
                if claim.reoffer:
                    # A failed send is left to recovery: raising would fail
                    # this delivery and end the Job's execution.
                    offer_materialization_run(
                        run_id=parsed_run_id, project_branch_id=persisted_project_branch_id
                    )
                return
            session.commit()

        token = claim.lease_token
        from backend.modules.ontology.tabular_mapping.materialization.progress import (
            StageTimings,
            stage_timings_payload,
        )

        # Keep diagnostics outside the work transaction so rollback cannot erase
        # completed preparation phases before the first output checkpoint.
        attempt_timings = StageTimings()
        # Set by ``work`` when the exception that ends the run is a
        # configuration failure no retry can clear; ``record_failure`` stamps it.
        deterministic_failure: str | None = None
        # The access rule that refused the run, when the database named one.
        refused_rule: uuid.UUID | None = None

        def work() -> None:
            nonlocal deterministic_failure, refused_rule
            from backend.modules.ontology.projection.materialization_deterministic_failure import (
                classify_deterministic_failure,
                refused_access_rule,
            )
            from backend.workers.tabular_materialization import execute_materialization_run

            check_cancellation(runtime.get_session, run_id=parsed_run_id)
            from backend.workers.tabular_materialization_retry import (
                preserve_database_retry,
            )

            try:
                with materialization_lease(run_id=parsed_run_id, lease_token=token) as lease:
                    execute_materialization_run(
                        run_id=parsed_run_id,
                        lease=lease,
                        lease_token=token,
                        include_inferred_relationships=include_inferred_relationships,
                        stage_timings_sec=attempt_timings,
                    )
            except Exception as exc:
                deterministic_failure = classify_deterministic_failure(exc)
                refused_rule = refused_access_rule(exc)
                # The work session and lease context have exited before this
                # independent transaction preserves the committed checkpoint.
                if preserve_database_retry(
                    runtime.get_session, run_id=parsed_run_id, lease_token=token, error=exc
                ):
                    logger.warning(
                        "materialization %s queued one transient database retry", parsed_run_id
                    )
                    return
                raise

        def on_cancelled(exc: BaseException) -> None:
            del exc
            logger.info("materialization run %s cancelled", parsed_run_id)
            cancel_run(runtime.get_session, run_id=parsed_run_id, lease_token=token)

        def record_failure(
            *,
            run_id: uuid.UUID,
            lease_token: uuid.UUID,
            message: str,
            failure_kind: str | None = None,
        ) -> None:
            fail_run(
                runtime.get_session,
                run_id=run_id,
                lease_token=lease_token,
                message=message,
                failure_kind=failure_kind or FAILURE_ERROR,
                stage_timings=(stage_timings_payload(attempt_timings) if attempt_timings else None),
                deterministic_failure=deterministic_failure,
            )
            if deterministic_failure == UNAPPROVED_ACCESS_INPUT:
                note_access_refusal(runtime.get_session, run_id=run_id, rule_id=refused_rule)

        from backend.modules.ontology.projection.materialization_deterministic_failure import (
            UNAPPROVED_ACCESS_INPUT,
            deterministic_failure_message,
            note_access_refusal,
        )
        from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
            native_failure_message,
        )

        def failure_message(exc: Exception) -> str:
            return deterministic_failure_message(exc) or native_failure_message(exc)

        def free_admission() -> None:
            # This run no longer holds project or tenant admission, whether it
            # completed, failed or was cancelled. A run refused for that slot
            # waits on no one else, so hand it the slot now rather than after
            # the sweep.
            offer_next_admission_waiter(
                runtime.get_session,
                project_id=persisted_run.project_id,
                tenant_id=persisted_run.tenant_id,
            )

        try:
            guard_run(
                run_id=parsed_run_id,
                lease_token=token,
                label="materialization run",
                work=work,
                record_failure=record_failure,
                record_interruption=interruption_handoff_recorder(
                    runtime.get_session, RUN_KIND, label="materialization"
                ),
                cancelled_exception=MaterializationCancelled,
                on_cancelled=on_cancelled,
                failure_message=failure_message,
            )
        except Exception:
            free_admission()
            raise
        free_admission()


@dramatiq.actor(
    queue_name="quick_materialization",
    max_retries=0,
    time_limit=MATERIALIZATION_RUN_KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_quick_materialization_actor(
    run_id: str,
    include_inferred_relationships: bool | None = None,
    project_branch_id: str | None = None,
    lease_token: str | None = None,
) -> None:
    """The same work on the queue an always-on worker serves (``quick_lane``)."""

    _run_materialization(
        run_id, include_inferred_relationships, project_branch_id, lease_token, quick=True
    )


__all__ = ["run_quick_materialization_actor", "run_tabular_materialization_actor"]
