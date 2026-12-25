"""Worker actor for durable, resumable tabular typed-property indexing."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Any, cast

import dramatiq
from sqlalchemy import text, update
from sqlmodel import col

from backend.core.runtime.sessions import progress_session
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult
    from sqlmodel import Session

    from backend.core.runtime import RunLeaseHandle

logger = logging.getLogger(__name__)

_APPLICATION_STAGE_TOKEN = {
    "load-entity-page": "load",
    "index-properties": "index",
    "commit-page": "commit",
}


def _tag_property_index_session(session: Session, parent_run_id: uuid.UUID, stage: str) -> None:
    """Make live PostgreSQL activity attributable without leaking pool state."""

    stage_token = _APPLICATION_STAGE_TOKEN[stage]
    application_name = f"pi:{stage_token}:{parent_run_id.hex}"
    session.execute(
        text("SELECT set_config('application_name', :name, true)"),
        {"name": application_name},
    )


def _persist_unmeasured_terminal_snapshot(
    session: Session,
    *,
    run_id: uuid.UUID,
    status: str,
    telemetry: Mapping[str, object],
) -> None:
    """Persist transition timing; this follow-up commit is explicitly unmeasured."""

    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(TabularOntologyPropertyIndexRun)
            .where(col(TabularOntologyPropertyIndexRun.id) == run_id)
            .where(col(TabularOntologyPropertyIndexRun.status) == status)
            .values(telemetry=telemetry)
        ),
    )
    if result.rowcount != 1:
        raise RuntimeError(f"property index run {run_id} lost terminal status {status}")
    session.commit()


# Derived from the run kind: the deadline is the real bound, and dramatiq's
# thread kill must stay behind it.
@dramatiq.actor(
    queue_name="tabular_materialization",
    max_retries=0,
    time_limit=PROPERTY_INDEX_RUN_KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_tabular_property_index_actor(
    run_id: str,
    project_branch_id: str | None = None,
    lease_token: str | None = None,
) -> None:
    try:
        parsed_run_id = uuid.UUID(run_id)
        parsed_lease_token = uuid.UUID(lease_token) if lease_token else None
    except ValueError:
        logger.warning("Invalid tabular property index message run_id=%r", run_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.ops.drain_lease import hold_drain_lease
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.core.runtime import Refused, adopt_run, claim_run, run_lease
    from backend.core.runtime.actor import guard_run
    from backend.modules.ontology.tabular_mapping.property_index_runs import (
        PropertyIndexCancelled,
    )

    runtime.refresh_settings_overrides()
    try:
        branch_id = resolve_project_branch_argument(project_branch_id)
    except ValueError:
        logger.warning("Invalid property index project_branch_id=%r", project_branch_id)
        return

    with selected_branch_scope(branch_id):
        with runtime.get_session() as session:
            claim = (
                adopt_run(session, PROPERTY_INDEX_RUN_KIND, parsed_run_id, parsed_lease_token)
                if parsed_lease_token is not None
                else claim_run(session, PROPERTY_INDEX_RUN_KIND, parsed_run_id)
            )
            if isinstance(claim, Refused):
                session.commit()
                logger.info("property index run %s not claimed: %s", parsed_run_id, claim.reason)
                return
            session.commit()
        token = claim.lease_token

        def work() -> None:
            with run_lease(PROPERTY_INDEX_RUN_KIND, parsed_run_id, lease_token=token) as lease:
                execute_property_index_run(run_id=parsed_run_id, lease=lease, lease_token=token)

        def on_cancelled(_exc: BaseException) -> None:
            from backend.core.runtime import cancel_run
            from backend.models.base import utcnow
            from backend.modules.ontology.tabular_mapping.property_index_telemetry import (
                PropertyIndexTelemetry,
            )

            now = utcnow()
            with runtime.get_session() as session:
                run = session.get(TabularOntologyPropertyIndexRun, parsed_run_id)
                telemetry = PropertyIndexTelemetry()
                try:
                    telemetry.load(run.telemetry if run is not None else {})
                    with telemetry.stage("terminal_cancel_transition"):
                        cancel_run(
                            session,
                            PROPERTY_INDEX_RUN_KIND,
                            parsed_run_id,
                            lease_token=token,
                            status="cancelled",
                            values={
                                "stage": "cancelled",
                                "active_stage_started_at": now,
                                "active_stage_heartbeat_at": now,
                                "telemetry": telemetry.payload(),
                            },
                        )
                        session.commit()
                    _persist_unmeasured_terminal_snapshot(
                        session,
                        run_id=parsed_run_id,
                        status="cancelled",
                        telemetry=telemetry.payload(),
                    )
                finally:
                    telemetry.close()

        def record_failure(
            *,
            run_id: uuid.UUID,
            lease_token: uuid.UUID,
            message: str,
            failure_kind: str | None = None,
        ) -> None:
            from backend.core.runtime import FAILURE_ERROR, fail_run
            from backend.models.base import utcnow
            from backend.modules.ontology.tabular_mapping.property_index_telemetry import (
                PropertyIndexTelemetry,
            )

            now = utcnow()
            with runtime.get_session() as session:
                run = session.get(TabularOntologyPropertyIndexRun, run_id)
                telemetry = PropertyIndexTelemetry()
                try:
                    telemetry.load(run.telemetry if run is not None else {})
                    with telemetry.stage("terminal_failure_transition"):
                        fail_run(
                            session,
                            PROPERTY_INDEX_RUN_KIND,
                            run_id,
                            lease_token=lease_token,
                            error=message,
                            failure_kind=failure_kind or FAILURE_ERROR,
                            values={
                                "stage": "failed",
                                "active_stage_started_at": now,
                                "active_stage_heartbeat_at": now,
                                "telemetry": telemetry.payload(),
                            },
                        )
                        session.commit()
                    _persist_unmeasured_terminal_snapshot(
                        session,
                        run_id=run_id,
                        status="failed",
                        telemetry=telemetry.payload(),
                    )
                finally:
                    telemetry.close()

        with hold_drain_lease("property-index", label=f"run={parsed_run_id}"):
            guard_run(
                run_id=parsed_run_id,
                lease_token=token,
                label="tabular property index run",
                work=work,
                record_failure=record_failure,
                cancelled_exception=PropertyIndexCancelled,
                on_cancelled=on_cancelled,
            )


def execute_property_index_run(
    *, run_id: uuid.UUID, lease: RunLeaseHandle, lease_token: uuid.UUID
) -> None:
    import backend.workers.runtime as runtime
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.runtime import apply_run_timeouts, complete_run, lock_run_for_commit
    from backend.models.base import utcnow
    from backend.modules.ontology.tabular_mapping.bounded_property_index import (
        bounded_index_page,
        bounded_index_parent,
        reconcile_bounded_index_page,
    )
    from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
        release_property_index_graph_refresh,
    )
    from backend.modules.ontology.tabular_mapping.materialization.postprocessing import (
        index_materialized_entity_properties,
    )
    from backend.modules.ontology.tabular_mapping.property_index_runs import (
        PropertyIndexPage,
        assert_property_index_not_cancelled,
        property_index_entity_page,
        record_property_index_progress,
        record_property_index_stage,
        record_property_index_telemetry,
    )
    from backend.modules.ontology.tabular_mapping.property_index_telemetry import (
        PropertyIndexTelemetry,
    )

    done = 0
    rows_total = 0
    totals_loaded = False

    def publish_active(payload: Mapping[str, object]) -> None:
        if not totals_loaded:
            return
        record_property_index_telemetry(
            run_id=run_id,
            lease_token=lease_token,
            done=done,
            total=rows_total,
            telemetry=payload,
            session_factory=progress_session,
        )

    telemetry = PropertyIndexTelemetry(active_publisher=publish_active)
    try:
        while True:
            lease.check()
            with runtime.get_session() as session:
                with telemetry.stage("load_run_state"):
                    apply_run_timeouts(session, PROPERTY_INDEX_RUN_KIND)
                    run = session.get(TabularOntologyPropertyIndexRun, run_id)
                    if run is None:
                        raise ValueError("The property index run record no longer exists")
                    recovery_parent = bounded_index_parent(session, run)
                    telemetry.load(run.telemetry)
                    rows_total = run.rows_total
                    done = run.rows_processed
                    totals_loaded = True
                with telemetry.stage("publish_stage_boundary"):
                    with telemetry.persistence_fence():
                        record_property_index_stage(
                            run_id=run_id,
                            lease_token=lease_token,
                            stage="load_entity_page",
                            done=done,
                            total=rows_total,
                            telemetry=telemetry.payload(),
                            session_factory=progress_session,
                        )
                with telemetry.stage("load_entity_page", pages=1):
                    _tag_property_index_session(
                        session, run.materialization_run_id, "load-entity-page"
                    )
                    assert_property_index_not_cancelled(session, run_id)
                    page = property_index_entity_page(session, run)
                    if recovery_parent is not None:
                        page = bounded_index_page(recovery_parent, page)
                telemetry.raise_publisher_error()
                if not page.entity_ids:
                    now = utcnow()
                    lease.prepare_terminalization()
                    from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
                        lock_property_index_parent,
                    )

                    lock_property_index_parent(session, run)
                    lock_run_for_commit(session, PROPERTY_INDEX_RUN_KIND, run_id, lease_token)
                    with telemetry.persistence_fence():
                        # The sampler may have observed a control-plane failure
                        # after the last checkpoint. Holding the same fence as
                        # publication prevents a new sampler failure from
                        # racing this final success transition.
                        telemetry.raise_publisher_error()
                        with telemetry.stage("terminal_success_transition"):
                            complete_run(
                                session,
                                PROPERTY_INDEX_RUN_KIND,
                                run_id,
                                lease_token=lease_token,
                                status="completed",
                                values={
                                    "stage": "completed",
                                    "rows_processed": rows_total,
                                    "work_units_done": rows_total,
                                    "error": None,
                                    "active_stage_started_at": now,
                                    "active_stage_heartbeat_at": now,
                                    "telemetry": telemetry.payload(),
                                },
                            )
                            release_property_index_graph_refresh(session, run)
                            session.commit()
                        _persist_unmeasured_terminal_snapshot(
                            session,
                            run_id=run_id,
                            status="completed",
                            telemetry=telemetry.payload(),
                        )
                    from backend.core.ontology.branch_visibility import is_main_owned

                    if is_main_owned(run, session):
                        # Main-only: this cache never reflects a branch's
                        # edits, so a branch-scoped index run must not
                        # refresh it (see facet_summary.py). Marked dirty
                        # here (committed) as well as dispatched: dirty
                        # persists even if the dispatch below is lost (a
                        # broker hiccup), so the periodic sweep still
                        # eventually catches it up.
                        #
                        # Only THIS mapping's own properties, not the whole
                        # project: a property-index run only ever writes the
                        # properties its own mapping declares, so marking
                        # every property in the project dirty on every
                        # mapping's routine reindex forces a full rescan of
                        # properties nothing touched -- on a wide project,
                        # hundreds of properties re-walked per mapping run.
                        # A merge still marks the whole project dirty (see
                        # project_branches.py) since it can promote or fold
                        # arbitrary properties, not just one mapping's.
                        from backend.models.tables.tabular_ontology import (
                            TabularOntologyMapping,
                        )
                        from backend.modules.ontology.property_values.facet_summary import (
                            mark_project_properties_facet_summary_dirty,
                        )
                        from backend.modules.ontology.tabular_mapping.common import (
                            mapped_property_names,
                        )
                        from backend.workers.property_facet_summary import (
                            dispatch_property_facet_summary_refresh,
                        )

                        mapping = session.get(TabularOntologyMapping, run.mapping_id)
                        property_names = mapped_property_names(
                            mapping.mapping_config if mapping is not None else None
                        )
                        mark_project_properties_facet_summary_dirty(
                            session, run.project_id, property_names
                        )
                        session.commit()
                        dispatch_property_facet_summary_refresh(project_id=run.project_id)
                    logger.info("property index run %s indexed %s entities", run_id, rows_total)
                    return
                with telemetry.stage("publish_stage_boundary"):
                    with telemetry.persistence_fence():
                        record_property_index_stage(
                            run_id=run_id,
                            lease_token=lease_token,
                            stage="index_typed_property_values",
                            done=done,
                            total=rows_total,
                            telemetry=telemetry.payload(),
                            session_factory=progress_session,
                        )
                with telemetry.stage(
                    "index_typed_property_values", items=lambda: len(page.entity_ids), pages=1
                ):
                    _tag_property_index_session(
                        session, run.materialization_run_id, "index-properties"
                    )
                    with tenant_scope(run.tenant_id), telemetry.property_writes.capture():

                        def check_index_chunk(
                            _stage: str, _processed: int | None, _total: int | None
                        ) -> None:
                            lease.check()
                            assert_property_index_not_cancelled(session, run_id)

                        if recovery_parent is not None:
                            processed_ids = reconcile_bounded_index_page(
                                session,
                                parent=recovery_parent,
                                run=run,
                                entity_ids=page.entity_ids,
                                check_cancel=lambda: check_index_chunk(
                                    "index_recovery", None, None
                                ),
                            )
                            page = PropertyIndexPage(processed_ids, set())
                        else:
                            index_materialized_entity_properties(
                                session,
                                project_id=run.project_id,
                                tenant_id=run.tenant_id,
                                materialized_entity_ids=page.entity_ids,
                                new_entity_ids=page.new_entity_ids,
                                progress_callback=check_index_chunk,
                                stage_timings_sec={},
                            )
                    telemetry.raise_publisher_error()
                done = min(run.rows_processed + len(page.entity_ids), rows_total)
                lease.check()
                with telemetry.stage("publish_stage_boundary"):
                    with telemetry.persistence_fence():
                        record_property_index_stage(
                            run_id=run_id,
                            lease_token=lease_token,
                            stage="commit_page",
                            done=run.rows_processed,
                            total=rows_total,
                            telemetry=telemetry.payload(),
                            session_factory=progress_session,
                        )
                with telemetry.stage("commit_page", items=len(page.entity_ids), pages=1):
                    _tag_property_index_session(session, run.materialization_run_id, "commit-page")
                    lock_run_for_commit(session, PROPERTY_INDEX_RUN_KIND, run_id, lease_token)
                    if recovery_parent is not None:
                        session.execute(
                            update(TabularOntologyPropertyIndexRun)
                            .where(col(TabularOntologyPropertyIndexRun.id) == run_id)
                            .values(
                                rows_processed=done,
                                work_units_done=done,
                                cursor_entity_id=page.entity_ids[-1],
                            )
                        )
                    session.commit()
                    telemetry.property_writes.committed()
            with telemetry.stage("publish_stage_boundary"):
                with telemetry.persistence_fence():
                    record_property_index_stage(
                        run_id=run_id,
                        lease_token=lease_token,
                        stage="publish_page_progress",
                        done=done,
                        total=rows_total,
                        telemetry=telemetry.payload(),
                        session_factory=progress_session,
                    )
            with telemetry.stage("publish_page_progress", items=len(page.entity_ids), pages=1):
                with telemetry.persistence_fence():
                    record_property_index_progress(
                        run_id=run_id,
                        lease_token=lease_token,
                        done=done,
                        total=rows_total,
                        cursor_entity_id=page.entity_ids[-1],
                        telemetry=telemetry.payload(),
                        session_factory=progress_session,
                    )
    except BaseException:
        # Preserve the original lifecycle exception. A superseded lease must
        # not be masked by a best-effort final telemetry write.
        if totals_loaded:
            with suppress(Exception):
                with telemetry.persistence_fence():
                    record_property_index_telemetry(
                        run_id=run_id,
                        lease_token=lease_token,
                        done=done,
                        total=rows_total,
                        telemetry=telemetry.payload(),
                        session_factory=progress_session,
                    )
        raise
    finally:
        telemetry.close()


__all__ = ["execute_property_index_run", "run_tabular_property_index_actor"]
