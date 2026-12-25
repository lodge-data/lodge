"""Access contention retries the exact saved materialization without charging a failure."""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.tabular_mapping.materialization import input_writes
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    MaterializationInputContended,
    prepare_materialization_run_inputs,
)
from backend.tests.integration.modeling.materialization_input_dml_support import _worker
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _complete_queued_materialization,
)
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.integration.tabular.test_materialization_input_writer import (
    _authority,
    _prepare,
    _run,
    _values,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    remove_owned_lineage as remove_owned_lineage,
)
from backend.tests.integration.tabular.test_materialization_input_writer import (
    world as world,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.workers.materialization_input_retry import defer_materialization_input_contention

pytestmark = pytest.mark.integration

_PROJECT_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))")


def test_runtime_metadata_rls_cannot_hide_the_need_for_a_project_fence(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        mapping_id = _prepare(w)
        _setup(session, w.f)
        run = enqueue_materialization_run(
            session,
            mapping=session.get(TabularOntologyMapping, mapping_id),
            datatable=session.get(DataTable, w.table_id),
            tenant_id=w.f.tenant,
            actor_id=uuid.UUID(w.f.principal.principal_id),
            include_inferred_relationships=False,
        )
        session.commit()
        with w.owner_engine.connect() as blocker, blocker.begin():
            blocker.execute(
                _PROJECT_LOCK,
                {"p": w.f.project},
            )
            with w.as_viewer() as viewer:
                assert not viewer.session.scalar(
                    text("SELECT EXISTS(SELECT 1 FROM access_rules WHERE project_id=:p)"),
                    {"p": w.f.project},
                )
                with pytest.raises(MaterializationInputContended):
                    prepare_materialization_run_inputs(viewer.session, run)


def _governed_rebuild(w) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, uuid.UUID | None]:
    """A queued rebuild of a materialized mapping in a project access rules watch."""
    mapping_id = _prepare(w)
    _run(w, mapping_id)
    with Session(w.owner_engine) as session:
        _setup(session, w.f)
    _authority(w)
    with Session(w.owner_engine) as session:
        run = enqueue_materialization_run(
            session,
            mapping=session.get(TabularOntologyMapping, mapping_id),
            datatable=session.get(DataTable, w.table_id),
            tenant_id=w.f.tenant,
            actor_id=uuid.UUID(w.f.principal.principal_id),
            include_inferred_relationships=False,
            force_rebuild=True,
        )
        session.commit()
        return mapping_id, run.id, run.source_transaction_id, run.actor_id


@pytest.mark.parametrize("held", ["project", "row"])
def test_opposite_order_lock_hands_back_exact_run_then_retries(world, monkeypatch, held):
    w = world
    with system(monkeypatch):
        mapping_id, run_id, pin, actor = _governed_rebuild(w)
        # A fence still held when the wait ends hands the run back the same way.
        monkeypatch.setattr(input_writes, "_FENCE_WAIT", timedelta(milliseconds=200))
        with w.owner_engine.connect() as blocker, blocker.begin():
            if held == "project":
                blocker.execute(
                    _PROJECT_LOCK,
                    {"p": w.f.project},
                )
            else:
                blocker.execute(
                    text("SELECT id FROM entities WHERE source_mapping_id=:m FOR UPDATE"),
                    {"m": mapping_id},
                ).all()
            started = time.monotonic()
            with Session(w.owner_engine) as session:
                queued = _complete_queued_materialization(
                    session,
                    run_id,
                    lambda: Session(w.owner_engine),
                    monkeypatch,
                    expected_status="queued",
                )
                assert queued.attempt_count == 0
                assert queued.failure_kind is None
                assert queued.source_transaction_id == pin and queued.actor_id == actor
                assert queued.lease_token is None
                assert queued.blocked_reason == "Waiting for access input changes"
            assert time.monotonic() - started < 5
        with Session(w.owner_engine) as session:
            completed = _complete_queued_materialization(
                session, run_id, lambda: Session(w.owner_engine), monkeypatch
            )
            assert completed.id == run_id
            assert completed.source_transaction_id == pin and completed.actor_id == actor
            assert completed.attempt_count == 1
        assert _values(w, mapping_id) == {name: name for name in "abcdefghij"}


def test_a_leased_run_waits_its_turn_at_the_project_fence(world, monkeypatch):
    """Other fence users queue on the lock, so a run that only tried it never got in."""
    w = world
    with system(monkeypatch):
        mapping_id, run_id, _pin, _actor = _governed_rebuild(w)
        held = threading.Event()

        def hold_then_release() -> None:
            with w.owner_engine.connect() as holder, holder.begin():
                holder.execute(
                    _PROJECT_LOCK,
                    {"p": w.f.project},
                )
                held.set()
                time.sleep(2)

        holder = threading.Thread(target=hold_then_release)
        holder.start()
        try:
            assert held.wait(10)
            started = time.monotonic()
            with Session(w.owner_engine) as session:
                completed = _complete_queued_materialization(
                    session, run_id, lambda: Session(w.owner_engine), monkeypatch
                )
        finally:
            holder.join()
        assert time.monotonic() - started >= 1
        assert completed.attempt_count == 1 and completed.blocked_reason is None
        assert _values(w, mapping_id) == {name: name for name in "abcdefghij"}


@pytest.mark.parametrize("state", ["replaced", "cancelled", "expired", "deadline"])
def test_stale_contention_handoff_never_requeues_another_owner(world, monkeypatch, state):
    from datetime import timedelta

    from backend.core.runtime import Claimed
    from backend.models.base import utcnow
    from backend.modules.ontology.projection.async_runs import claim_materialization_run

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        mapping_id = _prepare(w)
        run = enqueue_materialization_run(
            session,
            mapping=session.get(TabularOntologyMapping, mapping_id),
            datatable=session.get(DataTable, w.table_id),
            tenant_id=w.f.tenant,
            actor_id=uuid.UUID(w.f.principal.principal_id),
            include_inferred_relationships=False,
        )
        session.commit()
        claimed = claim_materialization_run(session, run_id=run.id)
        assert isinstance(claimed, Claimed)
        session.commit()
        saved = session.get(TabularOntologyMaterializationRun, run.id)
        saved.rows_processed = 7
        if state == "replaced":
            saved.lease_token = uuid.uuid4()
        elif state == "cancelled":
            saved.cancel_requested_at = utcnow()
        elif state == "expired":
            saved.lease_expires_at = utcnow() - timedelta(seconds=1)
        else:
            saved.deadline_at = utcnow() - timedelta(seconds=1)
        session.add(saved)
        session.commit()
        token, attempts = saved.lease_token, saved.attempt_count
        assert not defer_materialization_input_contention(
            session, run_id=run.id, lease_token=claimed.lease_token
        )
        session.commit()
        session.refresh(saved)
        assert saved.status == "running" and saved.lease_token == token
        assert saved.attempt_count == attempts and saved.rows_processed == 7


def test_a_busy_lock_at_the_input_writer_hands_the_run_back(world, monkeypatch):
    """The writer's own access lock (taken where no rule watched the kind, so the
    fence was skipped) retries the run instead of failing it after its work."""
    w = world

    @contextmanager
    def locking_writer(session, project_id, *_args, **_kwargs):
        session.execute(
            _PROJECT_LOCK,
            {"p": project_id},
        )
        yield

    with _worker(w, monkeypatch) as worker:
        monkeypatch.setattr(input_writes, "_fence_project_inputs", lambda *_a, **_k: None)
        monkeypatch.setattr(input_writes, "grant_input_writer", locking_writer)
        with w.owner_engine.connect() as blocker, blocker.begin():
            blocker.execute(
                _PROJECT_LOCK,
                {"p": w.f.project},
            )
            worker.session.execute(text("SET LOCAL lock_timeout = '200ms'"))
            with pytest.raises(MaterializationInputContended):
                with input_writes.materialization_input_write(
                    worker.session, "asset_edge", [uuid.uuid4()]
                ):
                    pytest.fail("the write must not run without the lock")
        worker.session.rollback()
