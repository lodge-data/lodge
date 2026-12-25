"""Output tables never take, drop, or overwrite another table's physical name.

Physical names derive from display names, and display names are not unique.
A transform named like an existing uploaded table used to derive that table's
``pg_table_name``, run ``DROP TABLE IF EXISTS`` on it, and then fail on the
unique constraint; only the transaction rollback saved the other table.
"""

from __future__ import annotations

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.owner_operations import create_asset_table, drop_asset_table
from backend.core.security.sql_safety import PG_DATA_TABLE_RE, build_data_table_name
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.ingestion.physical_names import allocate_data_table_name
from backend.core.transforms.execution.python_materialization import materialize_python_output
from backend.core.transforms.execution.sql import TransformExecutionError, execute_sql_transform
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.unit.misc.sql_executor_test_helpers import (
    project_pg_name,
    seed_input_datatable,
    seed_transform,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("app")]


@pytest.fixture(autouse=True)
def local_storage(monkeypatch, tmp_path):
    from backend.modules.object_storage.local import LocalFilesystemBackend

    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)


def _relation_rows(session: Session, pg_name: str) -> list[tuple]:
    return [tuple(row) for row in session.execute(text(f'SELECT id, label FROM "{pg_name}"'))]


def _seed_named_legacy_table(session: Session, project: Project, name: str) -> DataTable:
    table = seed_input_datatable(
        session,
        project,
        pg_name=project_pg_name(project, name),
        rows=[{"id": 7, "label": "keep me"}],
    )
    table.display_name = name
    session.add(table)
    session.commit()
    return table


def test_sql_transform_named_like_a_legacy_table_leaves_it_untouched(
    db_session: Session, project: Project
) -> None:
    victim = _seed_named_legacy_table(db_session, project, "orders")
    source = seed_input_datatable(
        db_session,
        project,
        pg_name=project_pg_name(project, "orders_source"),
        rows=[{"id": 1, "label": "new"}],
    )
    transform = seed_transform(
        db_session,
        project,
        display_name="orders",
        source_code=f'SELECT * FROM "{source.pg_table_name}"',
    )

    first = execute_sql_transform(db_session, transform)
    db_session.commit()
    second = execute_sql_transform(db_session, transform)
    db_session.commit()

    assert first.pg_table_name != victim.pg_table_name
    assert PG_DATA_TABLE_RE.fullmatch(first.pg_table_name)
    # A re-run keeps its allocated name instead of reallocating each time.
    assert second.pg_table_name == first.pg_table_name
    assert second.output_datatable_id == first.output_datatable_id
    assert _relation_rows(db_session, first.pg_table_name) == [(1, "new")]
    db_session.refresh(victim)
    assert victim.pg_table_name == project_pg_name(project, "orders")
    assert _relation_rows(db_session, victim.pg_table_name) == [(7, "keep me")]


def test_sql_transform_named_like_an_uploaded_table_keeps_the_upload(
    db_session: Session, project: Project
) -> None:
    upload = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Customers",
        df=pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        source_filename="customers.csv",
        content_hash="customers-v1",
    )
    db_session.commit()
    upload_pg_name = upload.pg_table_name
    upload_transaction = upload.live_transaction_id
    transform = seed_transform(
        db_session,
        project,
        display_name="Customers",
        source_code=f'SELECT id FROM "{upload_pg_name}" WHERE id = 2',
    )

    result = execute_sql_transform(db_session, transform)
    db_session.commit()

    assert result.output_datatable_id != upload.id
    assert result.pg_table_name != upload_pg_name
    assert result.row_count == 1
    db_session.refresh(upload)
    assert upload.pg_table_name == upload_pg_name
    assert upload.live_transaction_id == upload_transaction
    assert upload.row_count == 2


def test_python_transform_output_never_drops_another_tables_relation(
    db_session: Session, project: Project
) -> None:
    victim = _seed_named_legacy_table(db_session, project, "scores")
    transform = seed_transform(
        db_session, project, display_name="scores", source_code="", kind="python"
    )

    output_id, output_pg, row_count, _columns, _lineage = materialize_python_output(
        db_session,
        transform,
        pd.DataFrame({"id": [3], "label": ["python"]}),
        snapshots={},
        error_cls=TransformExecutionError,
        bad_output_name_message="bad name",
        output_col_message="bad column",
    )
    db_session.commit()

    assert output_pg != victim.pg_table_name
    assert row_count == 1
    assert output_id != victim.id
    assert _relation_rows(db_session, output_pg) == [(3, "python")]
    assert _relation_rows(db_session, victim.pg_table_name) == [(7, "keep me")]


def test_uploads_sharing_a_display_name_get_distinct_physical_names(
    db_session: Session, project: Project
) -> None:
    first = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Roster",
        df=pd.DataFrame({"id": [1]}),
        content_hash="roster-a",
    )
    second = create_table_from_dataframe(
        db_session,
        project.id,
        display_name="Roster",
        df=pd.DataFrame({"id": [2]}),
        content_hash="roster-b",
    )
    db_session.commit()

    assert first.id != second.id
    assert first.pg_table_name == build_data_table_name(project.id, "Roster")
    assert second.pg_table_name != first.pg_table_name
    assert PG_DATA_TABLE_RE.fullmatch(second.pg_table_name)


def test_allocation_skips_an_unregistered_relation(db_session: Session, project: Project) -> None:
    orphan = build_data_table_name(project.id, "orphaned relation")
    create_asset_table(db_session, orphan, [("id", "INTEGER")])

    allocated = allocate_data_table_name(db_session, project.id, "orphaned relation")

    assert allocated != orphan
    assert allocated.startswith(orphan + "_")


def test_suffixed_names_stay_valid_for_long_display_names(project: Project) -> None:
    name = build_data_table_name(project.id, "x" * 200, suffix="0123abcd")

    assert PG_DATA_TABLE_RE.fullmatch(name)
    assert name.endswith("_0123abcd")
    assert len(name) <= 63
    with pytest.raises(ValueError):
        build_data_table_name(project.id, "orders", suffix="DROP")


def test_concurrent_allocations_of_one_name_never_collide(engine, project: Project) -> None:
    """The second allocator waits for the first to commit, then takes a suffix."""

    import threading

    from sqlmodel import Session as SqlSession

    base = build_data_table_name(project.id, "concurrent roster")
    first = SqlSession(engine)
    results: dict[str, str] = {}
    try:
        assert allocate_data_table_name(first, project.id, "concurrent roster") == base
        create_asset_table(first, base, [("id", "INTEGER")])

        def second_allocator() -> None:
            with SqlSession(engine) as second:
                results["second"] = allocate_data_table_name(
                    second, project.id, "concurrent roster"
                )
                second.rollback()

        thread = threading.Thread(target=second_allocator)
        thread.start()
        thread.join(timeout=1)
        # Still waiting on the first allocator's transaction lock.
        assert thread.is_alive()
        first.commit()
        thread.join(timeout=30)
        assert not thread.is_alive()
        assert results["second"] != base
        assert results["second"].startswith(base + "_")
    finally:
        first.rollback()
        with engine.begin() as conn:
            drop_asset_table(conn, base)
        first.close()
