"""Execution rejection tests for the SQL transform executor."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.transforms.execution.sql import TransformExecutionError, execute_sql_transform
from backend.models.projects.projects import Project
from backend.tests.unit.misc.sql_executor_test_helpers import (
    make_pg_table,
    project_pg_name,
    seed_input_datatable,
    seed_transform,
)

pytestmark = pytest.mark.unit


class TestExecuteRejections:
    def test_non_sql_kind_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # Bypass Pydantic - set kind directly to a valid CHECK
        # value that isn't sql.
        t = seed_transform(
            db_session,
            project,
            display_name="py_only",
            source_code="print('hi')",
            kind="python",
        )
        with pytest.raises(TransformExecutionError, match="kind must be 'sql'"):
            execute_sql_transform(db_session, t)

    def test_validation_failure_does_not_create_pg_table(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Pin the ordering: validation runs BEFORE any DROP /
        CREATE. A rejected transform must NOT leave behind a
        partially-materialized table."""
        t = seed_transform(
            db_session,
            project,
            display_name="bad_dml",
            source_code="DELETE FROM upstream",
        )
        with pytest.raises(TransformExecutionError):
            execute_sql_transform(db_session, t)
        db_session.rollback()
        # Derive what pg_name would have been used + confirm
        # nothing was created.
        from backend.core.security.sql_safety import build_data_table_name

        pg_name = build_data_table_name(project.id, "bad_dml")
        existed = db_session.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :name"
            ),
            {"name": pg_name},
        ).first()
        assert existed is None

    def test_runtime_failure_message_scrubbed(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """When the SELECT parses cleanly AND clears the cross-
        project guard but Postgres rejects it at execution
        (e.g. missing column on a real upstream table), the
        TransformExecutionError must carry a generic message -
        raw psycopg2 text would leak schema / column / search-
        path names into HTTP responses."""
        upstream_pg = project_pg_name(project, "rt_err_up")
        make_pg_table(db_session, upstream_pg, [{"id": 1, "label": "x"}])
        t = seed_transform(
            db_session,
            project,
            display_name="bad_runtime",
            source_code=f'SELECT no_such_column FROM "{upstream_pg}"',
        )
        with pytest.raises(TransformExecutionError) as excinfo:
            execute_sql_transform(db_session, t)
        assert "see server logs" in str(excinfo.value)
        # Raw psycopg2 text would include words like
        # 'relation', 'does not exist', 'no_such_column'.
        # Confirm scrubbing.
        msg = str(excinfo.value)
        assert "no_such_column" not in msg
        assert "does not exist" not in msg
        assert excinfo.value.__cause__ is not None
        db_session.rollback()

    def test_missing_input_snapshot_names_the_input_and_repair(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=project_pg_name(project, "sql_missing_blob"),
            rows=[{"id": 1, "label": "x"}],
        )
        upstream.display_name = "Ontology Coverage Snapshot"
        db_session.add(upstream)
        db_session.commit()

        from backend.core.tables.duckdb import BlobUnavailableError

        def fail_read(*_args, **_kwargs):
            raise BlobUnavailableError("Parquet blob unavailable")

        monkeypatch.setattr(
            "backend.core.transforms.sql.stream_inputs.open_datatable_arrow_stream",
            fail_read,
        )

        t = seed_transform(
            db_session,
            project,
            display_name="missing_input_snapshot_sql",
            source_code="SELECT * FROM src",
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )

        with pytest.raises(TransformExecutionError) as excinfo:
            execute_sql_transform(db_session, t)

        msg = str(excinfo.value)
        assert "Input 'src'" in msg
        assert "Ontology Coverage Snapshot" in msg
        assert str(upstream.id) in msg
        assert "Rerun the upstream transform, connector, or table materialization" in msg
        assert "Parquet read failed; see server logs." in msg
        assert "Parquet blob unavailable" not in msg
