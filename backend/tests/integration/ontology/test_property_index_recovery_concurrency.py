"""Independent PostgreSQL connections exercise recovery admission and terminal fences."""

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import principal_scope
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping.property_index_recovery import (
    POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
)
from backend.tests.integration.ontology.test_property_index_recovery import _admit, _fixture
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)

pytestmark = pytest.mark.integration


def test_concurrent_admissions_offer_one_successor(committed, monkeypatch):
    db_session, project, engine = committed
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    child.status = "failed"
    db_session.add(child)
    db_session.commit()
    parent_id, mapping_id, table_id = parent.id, mapping.id, table.id
    barrier = Barrier(2)

    def admit():
        with Session(engine) as session:
            parent_row = session.get(type(parent), parent_id)
            mapping_row = session.get(TabularOntologyMapping, mapping_id)
            table_row = session.get(DataTable, table_id)
            barrier.wait(timeout=5)
            _admit(session, parent_row, mapping_row, table_row)
            pending = session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES, set())
            session.commit()
            return pending

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(admit), pool.submit(admit)]
        offers = [future.result(timeout=10) for future in futures]
    assert sum(map(len, offers)) == 1
    db_session.expire_all()
    rows = db_session.exec(select(TabularOntologyPropertyIndexRun)).all()
    assert len(rows) == 2 and sum(row.is_current for row in rows) == 1


def test_active_completion_child_lock_does_not_deadlock_admission(committed, monkeypatch):
    db_session, project, engine = committed
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import text

    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    child.status = "running"
    db_session.add(child)
    db_session.commit()
    ids = parent.id, mapping.id, table.id
    db_session.exec(
        select(TabularOntologyPropertyIndexRun)
        .where(col(TabularOntologyPropertyIndexRun.id) == child.id)
        .with_for_update()
    ).one()

    def admit():
        with Session(engine) as session:
            session.execute(text("SET LOCAL lock_timeout = '2s'"))
            _admit(
                session,
                session.get(type(parent), ids[0]),
                session.get(TabularOntologyMapping, ids[1]),
                session.get(DataTable, ids[2]),
            )
            session.commit()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(admit).result(timeout=5)
    db_session.rollback()


@pytest.fixture
def committed(reader_database_url, project, db_session):
    """Separate owned DB: ordinary fixture commits are savepoints, not cross-session commits.

    Recovery is worker control work, so its sessions carry no reader.
    """
    from sqlalchemy import create_engine

    from backend.models.access.users import User
    from backend.models.projects.projects import Project

    source_user = db_session.get(User, project.owner_id)
    owned = create_engine(reader_database_url)
    try:
        with principal_scope(None), Session(owned) as session:
            session.add(User(**source_user.model_dump()))
            session.flush()
            copied = Project(**project.model_dump())
            session.add(copied)
            session.commit()
            yield session, copied, owned
    finally:
        owned.dispose()


def test_concurrent_parent_fences_transfer_zero_delta_debt_once(committed, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from backend.core.runtime import RunLeaseLost, complete_run, lock_run_for_commit
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.models.tables.tabular_property_index import TabularPropertyIndexWorkEntity
    from backend.modules.ontology.projection.materialization_run_kind import (
        MATERIALIZATION_RUN_KIND,
    )
    from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
        GRAPH_REFRESH_OPTION,
        defer_or_enqueue_graph_refresh,
    )
    from backend.modules.ontology.tabular_mapping.property_index_runs import (
        schedule_property_index_run,
    )

    session, project, engine = committed
    parent, old, mapping, table = _fixture(session, project, monkeypatch)
    ids = session.exec(
        select(TabularPropertyIndexWorkEntity.entity_id)
        .where(col(TabularPropertyIndexWorkEntity.materialization_run_id) == parent.id)
        .order_by(col(TabularPropertyIndexWorkEntity.entity_id))
    ).all()
    old.status, old.rows_processed, old.cursor_entity_id = "failed", 1, ids[0]
    session.add(old)
    token, generation = uuid.uuid4(), uuid.uuid4()
    newer = TabularOntologyMaterializationRun(
        tenant_id=parent.tenant_id,
        project_id=parent.project_id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        lease_token=token,
    )
    session.add(newer)
    session.commit()
    newer_id = newer.id
    barrier = Barrier(2)

    def finalize():
        with Session(engine) as transaction:
            barrier.wait(timeout=5)
            try:
                lock_run_for_commit(transaction, MATERIALIZATION_RUN_KIND, newer_id, token)
            except RunLeaseLost:
                return None
            row = transaction.get(TabularOntologyMaterializationRun, newer_id)
            child = schedule_property_index_run(
                transaction, materialization_run=row, rows_total=0, scratch_generation=generation
            )
            defer_or_enqueue_graph_refresh(transaction, row)
            complete_run(
                transaction,
                MATERIALIZATION_RUN_KIND,
                newer_id,
                lease_token=token,
                status="completed",
            )
            transaction.commit()
            return child.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(finalize), pool.submit(finalize)]
        results = [future.result(timeout=10) for future in futures]
    assert sum(value is not None for value in results) == 1
    session.expire_all()
    child = session.exec(
        select(TabularOntologyPropertyIndexRun).where(
            col(TabularOntologyPropertyIndexRun.materialization_run_id) == newer_id
        )
    ).one()
    assert child.rows_total == 2  # Uncertified baseline requires both accepted identities.
    assert set(
        session.exec(
            select(TabularPropertyIndexWorkEntity.entity_id).where(
                col(TabularPropertyIndexWorkEntity.materialization_run_id) == newer_id
            )
        ).all()
    ) == set(ids)
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "superseded"
    assert newer.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
