"""A failed materialization run reports what it committed, not zero.

The worker commits graph writes at phase checkpoints, so a run that fails
afterwards leaves real entities behind. These tests commit entities at
checkpoints, fail the run through each real failure writer, and compare the
stored counters with the graph and the run's own ledger.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.rows as materialization_rows
from backend.core.agent.ontology_workspace.tabular_run_payloads import _run_payload
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunEntity,
    TabularMaterializationRunKey,
)
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import fail_run
from backend.modules.ontology.tabular_mapping.materialization.committed_counts import (
    COMMITTED_COUNTS_OPTION,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.tests.support.row_stream_helpers import fake_open_row_stream
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _contribution_rows,
    _FencedCheckpoint,
    _kill_first_attempt,
    _mapping_fixture,
)
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    small_batches as small_batches,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


def _claim(db_session: Session, run: TabularOntologyMaterializationRun) -> uuid.UUID:
    """Give the run a live lease so the crash-path writer can fence on it."""

    token = uuid.uuid4()
    run.status = "running"
    run.lease_token = token
    db_session.add(run)
    db_session.commit()
    return token


def _crash_fail(
    db_session: Session,
    session_factory: Any,
    run: TabularOntologyMaterializationRun,
    message: str = "worker blew up",
) -> TabularOntologyMaterializationRun:
    run_id = run.id
    token = _claim(db_session, run)
    fail_run(session_factory, run_id=run_id, lease_token=token, message=message)
    db_session.expire_all()
    failed = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert failed is not None
    return failed


def _committed_probe_entities(db_session: Session, project: Project) -> list[Entity]:
    return list(
        db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.canonical_name).like("Probe %"),
            )
        )
    )


def test_a_crashed_run_reports_the_entities_its_checkpoints_committed(
    db_session: Session,
    session_factory: Any,
    project: Project,
    small_batches: None,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-crash-counts")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)
    committed = _committed_probe_entities(db_session, project)
    assert len(committed) == 4
    # Before the fix this run kept the column defaults: 0 / 0 / 0.
    assert run.entity_count == 0

    failed = _crash_fail(db_session, session_factory, run)

    assert failed.status == "failed"
    assert failed.error == "worker blew up"
    assert failed.entity_count == len(committed)
    assert failed.row_count == 4
    assert failed.relationship_count == 0
    # No source row failed; the run did.
    assert failed.failed_row_count == 0
    assert failed.execution_options[COMMITTED_COUNTS_OPTION] == {"status": "ledger"}
    payload = _run_payload(failed)
    assert payload["entity_count"] == len(committed)
    assert "committed before it failed" in payload["counts_note"]


def test_a_crashed_run_counts_real_row_failures_only(
    db_session: Session,
    session_factory: Any,
    project: Project,
    small_batches: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-crash-row-failure")
    original = materialization_rows._materialize_one_row

    def fail_second(*args: Any, **kwargs: Any) -> None:
        if kwargs["row_index"] == 1:
            raise RowDataError("deliberate row failure")
        original(*args, **kwargs)

    monkeypatch.setattr(materialization_rows, "_materialize_one_row", fail_second)
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)

    failed = _crash_fail(db_session, session_factory, run)

    assert failed.failed_row_count == 1
    assert failed.entity_count == len(_committed_probe_entities(db_session, project)) == 3
    assert failed.failures == [{"row_index": 1, "error": "deliberate row failure"}]


def test_a_run_that_committed_nothing_reports_zero_from_the_ledger(
    db_session: Session,
    session_factory: Any,
    project: Project,
) -> None:
    from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

    run = _queued_run(db_session, project, suffix="-nothing")

    failed = _crash_fail(db_session, session_factory, run)

    assert (failed.row_count, failed.entity_count, failed.relationship_count) == (0, 0, 0)
    assert failed.failed_row_count == 0
    assert failed.execution_options[COMMITTED_COUNTS_OPTION] == {"status": "ledger"}


def test_a_count_that_cannot_be_certified_is_reported_unavailable_not_zero(
    db_session: Session,
    session_factory: Any,
    project: Project,
    small_batches: None,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-crash-unavailable")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)
    # An unlogged scratch ledger is emptied by a database crash while the
    # cursor and the committed outputs survive.
    for model in (TabularMaterializationRunEntity, TabularMaterializationRunKey):
        db_session.execute(
            text(f"DELETE FROM {model.__tablename__} WHERE run_id = :run_id"),
            {"run_id": run.id},
        )
    db_session.commit()
    assert _contribution_rows(db_session, run.id)

    failed = _crash_fail(db_session, session_factory, run)

    option = failed.execution_options[COMMITTED_COUNTS_OPTION]
    assert option["status"] == "unavailable"
    assert "scratch ledger" in option["reason"]
    payload = _run_payload(failed)
    assert payload["entity_count"] is None
    assert payload["failed_row_count"] is None
    assert payload["counts_unavailable_reason"] == option["reason"]
    assert payload["status"] == "failed"


def test_an_in_band_failure_keeps_committed_counts_and_fakes_no_row_failure(
    db_session: Session,
    project: Project,
    small_batches: None,
) -> None:
    """The call site: a re-attempt refused by validation after a prior attempt committed."""

    table, mapping = _mapping_fixture(db_session, project, suffix="-inband")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)
    run_id = run.id
    # Drift the source so validation refuses the mapping; no row is at fault.
    table.columns = [column for column in table.columns if column["name"] != "role"]
    db_session.add(table)
    db_session.commit()

    original_stream = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = fake_open_row_stream(_ROWS, batch_size=3)
    try:
        failed = tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            existing_run=run,
            phase_checkpoint=_FencedCheckpoint(db_session, mapping_id=mapping.id),
        )
    finally:
        tabular_mapping.open_row_stream = original_stream
    db_session.commit()

    assert failed.id == run_id
    assert failed.status == "failed"
    assert failed.failures == [{"error": failed.error}]
    assert "schema no longer matches" in failed.error
    assert failed.failed_row_count == 0
    assert failed.entity_count == len(_committed_probe_entities(db_session, project)) == 4
    assert failed.row_count == 4
    assert failed.execution_options[COMMITTED_COUNTS_OPTION] == {"status": "ledger"}


def test_a_run_level_failure_before_any_output_leaves_failed_row_count_zero(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-nonrow")
    table.columns = [column for column in table.columns if column["name"] != "role"]
    db_session.add(table)
    db_session.commit()

    failed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=table.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert failed.status == "failed"
    assert failed.failed_row_count == 0
    assert failed.entity_count == 0
    assert failed.failures and "error" in failed.failures[0]


def test_entities_and_their_row_keys_commit_in_the_same_phase(
    db_session: Session,
    project: Project,
    small_batches: None,
) -> None:
    """A crash between phases cannot leave an entity without its row key.

    A re-run finds a row's entity through its contribution row key; an entity
    committed without one would be created a second time.
    """

    table, mapping = _mapping_fixture(db_session, project, suffix="-row-keys")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)

    entities = _committed_probe_entities(db_session, project)
    contributions = _contribution_rows(db_session, run.id)
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None
    ledger_rows = list(
        db_session.scalars(
            select(TabularMaterializationRunEntity).where(
                col(TabularMaterializationRunEntity.run_id) == run.id,
                col(TabularMaterializationRunEntity.generation) == cursor.scratch_generation,
            )
        )
    )
    assert len(entities) == cursor.rows_committed == 4
    assert {entity.id for entity in entities} == {c.entity_id for c in contributions}
    assert {entity.id for entity in entities} == {row.entity_id for row in ledger_rows}
    assert {c.row_key for c in contributions} == {row.row_key for row in ledger_rows}


def _recovery_failure(
    db_session: Session,
    run: TabularOntologyMaterializationRun,
    *,
    expired_deadline: bool,
) -> TabularOntologyMaterializationRun:
    """Fail a checkpointed run through the recovery sweep, not a worker."""

    from backend.core.ops.tasks.system.run_recovery import run_scheduled_run_recovery
    from backend.models.base import utcnow
    from backend.modules.ontology.projection.async_runs import RUN_KIND

    run_id = run.id
    run.status = "running"
    run.lease_token = uuid.uuid4()
    run.first_claimed_at = utcnow() - RUN_KIND.max_duration
    if expired_deadline:
        run.deadline_at = utcnow() - RUN_KIND.deadline_grace - timedelta(minutes=1)
        run.lease_expires_at = utcnow() + timedelta(minutes=5)
    else:
        run.deadline_at = utcnow() + timedelta(hours=1)
        run.lease_expires_at = utcnow() - RUN_KIND.reclaim_grace - timedelta(minutes=1)
        run.attempt_count = RUN_KIND.max_attempts
    db_session.add(run)
    db_session.commit()
    for _tick in range(3):
        run_scheduled_run_recovery(db_session)
    db_session.expire_all()
    failed = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert failed is not None
    return failed


@pytest.mark.parametrize(
    ("expired_deadline", "failure_kind"),
    [(True, "deadline_exceeded"), (False, "attempt_cap_exceeded")],
)
def test_a_run_failed_by_the_recovery_sweep_reports_what_it_committed(
    db_session: Session,
    project: Project,
    small_batches: None,
    expired_deadline: bool,
    failure_kind: str,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-sweep-counts")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)

    failed = _recovery_failure(db_session, run, expired_deadline=expired_deadline)

    assert failed.status == "failed"
    assert failed.failure_kind == failure_kind
    assert failed.entity_count == len(_committed_probe_entities(db_session, project)) == 4
    assert failed.row_count == 4
    assert failed.failed_row_count == 0
    assert failed.execution_options[COMMITTED_COUNTS_OPTION] == {"status": "ledger"}


def test_a_swept_run_with_an_uncertifiable_ledger_is_unavailable_over_the_api(
    db_session: Session,
    project: Project,
    small_batches: None,
) -> None:
    from backend.models.tables.tabular_ontology_schemas import TabularOntologyMaterializationRunRead

    table, mapping = _mapping_fixture(db_session, project, suffix="-sweep-unavailable")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)
    for model in (TabularMaterializationRunEntity, TabularMaterializationRunKey):
        db_session.execute(
            text(f"DELETE FROM {model.__tablename__} WHERE run_id = :run_id"),
            {"run_id": run.id},
        )
    db_session.commit()

    failed = _recovery_failure(db_session, run, expired_deadline=True)

    assert failed.execution_options[COMMITTED_COUNTS_OPTION]["status"] == "unavailable"
    read = TabularOntologyMaterializationRunRead.model_validate(failed)
    assert read.entity_count is None
    assert read.row_count is None
    assert read.relationship_count is None
    assert read.failed_row_count is None
    assert (
        read.counts_unavailable_reason
        == failed.execution_options[COMMITTED_COUNTS_OPTION]["reason"]
    )


def test_the_api_read_model_reports_committed_counts_for_a_counted_failure(
    db_session: Session,
    session_factory: Any,
    project: Project,
    small_batches: None,
) -> None:
    from backend.models.tables.tabular_ontology_schemas import TabularOntologyMaterializationRunRead

    table, mapping = _mapping_fixture(db_session, project, suffix="-api-counted")
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=2)
    failed = _crash_fail(db_session, session_factory, run)

    read = TabularOntologyMaterializationRunRead.model_validate(failed)

    assert read.entity_count == 4
    assert read.failed_row_count == 0
    assert read.counts_unavailable_reason is None


def test_a_failed_run_without_a_marker_reads_as_uncounted_not_zero(
    db_session: Session,
    project: Project,
) -> None:
    """Every failed run recorded before the marker holds a default 0."""

    from backend.models.tables.tabular_ontology_schemas import (
        LEGACY_COUNTS_REASON,
        TabularOntologyMaterializationRunRead,
    )
    from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

    run = _queued_run(db_session, project, suffix="-legacy")
    run.status = "failed"
    run.error = "old failure"
    db_session.add(run)
    db_session.commit()

    read = TabularOntologyMaterializationRunRead.model_validate(run)
    assert read.entity_count is None
    assert read.failed_row_count is None
    assert read.counts_unavailable_reason == LEGACY_COUNTS_REASON
    payload = _run_payload(run)
    assert payload["entity_count"] is None
    assert payload["counts_unavailable_reason"] == LEGACY_COUNTS_REASON

    run.execution_options = {COMMITTED_COUNTS_OPTION: {"status": "ledger"}}
    certified = TabularOntologyMaterializationRunRead.model_validate(run)
    assert certified.entity_count == 0
    assert certified.counts_unavailable_reason is None
    assert _run_payload(run)["entity_count"] == 0

    run.status = "completed"
    run.execution_options = {}
    assert TabularOntologyMaterializationRunRead.model_validate(run).entity_count == 0
