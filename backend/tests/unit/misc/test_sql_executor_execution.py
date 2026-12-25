"""Execution happy-path tests for the SQL transform executor."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.transforms.execution.sql import execute_sql_transform
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.data_tables import DataTable
from backend.tests.unit.misc.sql_executor_test_helpers import (
    project_pg_name,
    seed_input_datatable,
    seed_transform,
)

# Storage metering resolves a session through the app's factory on re-runs.
# Install this test's factory rather than inheriting a closed prior session.
pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("app")]


@pytest.fixture(autouse=True)
def local_storage(monkeypatch, tmp_path):
    from backend.modules.object_storage.local import LocalFilesystemBackend

    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)


class TestExecuteHappyPath:
    def test_select_against_upstream_materializes_new_datatable(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=project_pg_name(project, "t14_up"),
            rows=[
                {"id": 1, "label": "alpha"},
                {"id": 2, "label": "beta"},
                {"id": 3, "label": "gamma"},
            ],
        )
        t = seed_transform(
            db_session,
            project,
            display_name="filter_to_alpha",
            source_code=(f"SELECT * FROM \"{upstream.pg_table_name}\" WHERE label = 'alpha'"),
        )

        result = execute_sql_transform(db_session, t)
        db_session.commit()

        # Output table physically exists with the expected rows.
        rows = db_session.execute(text(f'SELECT id, label FROM "{result.pg_table_name}"')).all()
        assert [tuple(r) for r in rows] == [(1, "alpha")]
        assert result.row_count == 1
        # DataTable row created.
        new_dt = db_session.get(DataTable, result.output_datatable_id)
        assert new_dt is not None
        assert new_dt.project_id == project.id
        assert new_dt.row_count == 1
        col_names = {c["name"] for c in new_dt.columns}
        assert col_names == {"id", "label"}
        # Transform stamped.
        db_session.refresh(t)
        assert t.output_asset_kind == "datatable"
        assert t.output_asset_id == new_dt.id
        assert new_dt.live_transaction_id is not None
        branch = db_session.exec(
            select(DataTableBranch)
            .where(DataTableBranch.datatable_id == new_dt.id)
            .where(DataTableBranch.is_default.is_(True))  # type: ignore[attr-defined]
        ).one()
        assert branch.head_transaction_id == new_dt.live_transaction_id

    def test_re_run_updates_in_place(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Running the same transform twice replaces the
        underlying table + updates the existing DataTable row.
        No new DataTable row is inserted (which would violate
        the pg_table_name unique constraint), and no orphan
        backing table is left behind."""
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=project_pg_name(project, "t14_rerun"),
            rows=[{"id": 1, "label": "x"}],
        )
        t = seed_transform(
            db_session,
            project,
            display_name="rerun_target",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
        )

        first = execute_sql_transform(db_session, t)
        db_session.commit()
        first_dt_id = first.output_datatable_id

        # Mutate upstream so the re-run produces a different
        # row count.
        db_session.execute(text(f"INSERT INTO \"{upstream.pg_table_name}\" VALUES (2, 'y')"))
        db_session.commit()

        second = execute_sql_transform(db_session, t)
        db_session.commit()

        # Same DataTable id (re-used, not re-inserted).
        assert second.output_datatable_id == first_dt_id
        # Updated row count.
        refreshed_dt = db_session.get(DataTable, first_dt_id)
        assert refreshed_dt is not None
        assert refreshed_dt.row_count == 2
        assert refreshed_dt.live_transaction_id is not None
        branch = db_session.exec(
            select(DataTableBranch)
            .where(DataTableBranch.datatable_id == first_dt_id)
            .where(DataTableBranch.is_default.is_(True))  # type: ignore[attr-defined]
        ).one()
        assert branch.head_transaction_id == refreshed_dt.live_transaction_id

    def test_rename_drops_old_underlying_table(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Renaming a transform between runs derives a new
        pg_table_name. The OLD pg table must be dropped so a
        rename cycle (rename to run to rename back to run) doesn't
        leak orphan tables every iteration."""
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=project_pg_name(project, "t14_ren"),
            rows=[{"id": 1, "label": "x"}],
        )
        t = seed_transform(
            db_session,
            project,
            display_name="original_name",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
        )
        first = execute_sql_transform(db_session, t)
        db_session.commit()
        old_pg = first.pg_table_name
        # Confirm old table exists.
        assert db_session.execute(text(f'SELECT COUNT(*) FROM "{old_pg}"')).scalar_one() == 1

        # Rename.
        t.display_name = "renamed_name"
        db_session.add(t)
        db_session.commit()

        second = execute_sql_transform(db_session, t)
        db_session.commit()

        assert second.pg_table_name != old_pg
        # Old underlying table no longer exists.
        existed = db_session.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :name"
            ),
            {"name": old_pg},
        ).first()
        assert existed is None
