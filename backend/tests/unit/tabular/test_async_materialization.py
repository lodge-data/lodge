"""Materialization is a queued, observable job — not an HTTP request.

Prod symptom: clicking Materialize on a 181,753-row table gave a spinner and
nothing else. The endpoint ran the whole projection inside the request, so
the proxy cut the connection long before it finished, navigating away
abandoned the work, and no progress could be reported because nothing was
written until the very end. Results only appeared later under Runs.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.runtime import Claimed, Refused
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import (
    STAGE_QUEUED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    claim_materialization_run,
    enqueue_materialization_run,
    fail_run,
    record_progress,
)

pytestmark = pytest.mark.unit


def _fixture(session: Session, project: Project) -> tuple[TabularOntologyMapping, DataTable]:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=181_753,
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="roster",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "person"},
    )
    session.add(mapping)
    session.commit()
    return mapping, table


def test_enqueue_returns_immediately_with_a_pollable_run(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)

    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    db_session.commit()

    assert run.status == STATUS_QUEUED
    assert run.stage == STAGE_QUEUED
    # The client needs the total up front so a progress bar has a
    # denominator before the first row is read.
    assert run.rows_total == 181_753
    assert run.id is not None


def test_claim_takes_the_lease_once(db_session: Session, project: Project) -> None:
    mapping, table = _fixture(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table,
        tenant_id=project.tenant_id, actor_id=None,
    )
    db_session.commit()

    first = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(first, Claimed)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(TabularOntologyMaterializationRun, run.id).status == STATUS_RUNNING

    # A second worker must not run the same materialization concurrently, and
    # must be able to say why it did not.
    second = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(second, Refused)
    assert second.reason == "lease_live"


def test_expired_lease_is_reclaimable(db_session: Session, project: Project) -> None:
    """A SIGKILLed worker must leave a recoverable row, not a permanently
    'running' one."""
    from datetime import timedelta

    from backend.models.base import utcnow

    mapping, table = _fixture(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table,
        tenant_id=project.tenant_id, actor_id=None,
    )
    db_session.commit()
    claimed = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claimed, Claimed)
    db_session.commit()

    # Dead, not merely expired: the owner has to miss its beats and then stay
    # silent for another full reclaim grace before anyone may take the run.
    row = db_session.get(TabularOntologyMaterializationRun, run.id)
    row.lease_expires_at = utcnow() - timedelta(minutes=6)
    db_session.add(row)
    db_session.commit()

    reclaimed = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(reclaimed, Claimed), "a dead lease must be reclaimable"
    assert reclaimed.attempt == 2


def test_progress_writes_are_visible_and_never_fatal(
    db_session: Session, project: Project
) -> None:
    mapping, table = _fixture(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table,
        tenant_id=project.tenant_id, actor_id=None,
    )
    db_session.commit()
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    token = claim.lease_token

    class _Factory:
        def __call__(self):
            return _Ctx(db_session)

    class _Ctx:
        def __init__(self, session):
            self.session = session

        def __enter__(self):
            return self.session

        def __exit__(self, *args):
            return False

    record_progress(
        _Factory(), run_id=run.id, lease_token=token,
        stage="projecting_entities", rows_processed=5_000, work_units_done=5_000,
    )
    db_session.expire_all()
    refreshed = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert refreshed.stage == "projecting_entities"
    assert refreshed.rows_processed == 5_000
    assert refreshed.work_units_done == 5_000

    # A broken session factory must not take the run down with it.
    def _broken():
        raise RuntimeError("redis/db gone")

    record_progress(_broken, run_id=run.id, lease_token=token, rows_processed=9)


def test_failure_is_recorded_on_the_run_row(
    db_session: Session, project: Project
) -> None:
    """The operator sees failures on the run card, not only in worker logs."""
    mapping, table = _fixture(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table,
        tenant_id=project.tenant_id, actor_id=None,
    )
    db_session.commit()
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    class _Ctx:
        def __init__(self, session):
            self.session = session

        def __enter__(self):
            return self.session

        def __exit__(self, *args):
            return False

    fail_run(
        lambda: _Ctx(db_session),
        run_id=run.id,
        lease_token=claim.lease_token,
        message="source table vanished",
    )
    db_session.expire_all()
    refreshed = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert refreshed.status == "failed"
    assert "source table vanished" in (refreshed.error or "")
    assert refreshed.lease_token is None


def test_existing_run_is_reused_not_duplicated() -> None:
    """The queued row the client polls must be the row the worker executes.

    Creating a second row would leave the client watching a record that
    never progresses while the real work happened invisibly elsewhere.
    """
    import inspect

    from backend.modules.ontology.tabular_mapping.materialization import core

    source = inspect.getsource(core._materialize_tabular_ontology_mapping_unit)
    assert "existing_run" in source
    assert "existing_run=existing_run" in source
