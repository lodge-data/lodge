"""Tests for the Python transform executor."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.misc.python_executor_helpers import *  # noqa: F403


class TestInputResolution:
    def test_missing_name_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = _seed_input(db_session, project, suffix="ir_no_name", rows=[])
        t = _seed_transform(
            db_session,
            project,
            display_name="no_name",
            source_code="def transform(inputs): return inputs",
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        )
        with pytest.raises(PythonExecutionError, match="missing a 'name'"):
            execute_python_transform(db_session, t, **_FAST_KW)

    def test_non_identifier_name_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = _seed_input(db_session, project, suffix="ir_bad_name", rows=[])
        t = _seed_transform(
            db_session,
            project,
            display_name="bad_name",
            source_code="def transform(inputs): return inputs",
            inputs=[
                {
                    "kind": "datatable",
                    "id": str(upstream.id),
                    "name": "../../etc/passwd",
                }
            ],
        )
        with pytest.raises(PythonExecutionError, match="valid Python identifier"):
            execute_python_transform(db_session, t, **_FAST_KW)

    def test_duplicate_name_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        a = _seed_input(db_session, project, suffix="ir_dup_a", rows=[])
        b = _seed_input(db_session, project, suffix="ir_dup_b", rows=[])
        t = _seed_transform(
            db_session,
            project,
            display_name="dup_name",
            source_code="def transform(inputs): return inputs",
            inputs=[
                {"kind": "datatable", "id": str(a.id), "name": "x"},
                {"kind": "datatable", "id": str(b.id), "name": "x"},
            ],
        )
        with pytest.raises(PythonExecutionError, match="duplicate input name"):
            execute_python_transform(db_session, t, **_FAST_KW)

    def test_missing_id_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="no_id",
            source_code="def transform(inputs): return inputs",
            inputs=[{"kind": "datatable", "id": str(uuid.uuid4()), "name": "x"}],
        )
        with pytest.raises(PythonExecutionError, match="not resolve"):
            execute_python_transform(db_session, t, **_FAST_KW)

    def test_cross_project_id_rejected(
        self,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        """A transform CANNOT read a DataTable from another
        project. This is the same threat the SQL executor's
        cross-project regex closes — here we enforce at input
        resolution because the input is declared as a typed
        reference, not a raw SQL identifier."""

        other = Project(
            id=uuid.uuid4(),
            name="other",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        # Seed an upstream in the OTHER project.
        other_pg = build_data_table_name(other.id, "secrets")
        _make_pg_table(db_session, other_pg, [{"id": 1, "label": "secret"}])
        other_dt = DataTable(
            id=uuid.uuid4(),
            project_id=other.id,
            display_name="secrets",
            pg_table_name=other_pg,
            columns=[
                {"name": "id", "type": "INTEGER"},
                {"name": "label", "type": "TEXT"},
            ],
            row_count=1,
            source_filename="x.csv",
        )
        db_session.add(other_dt)
        db_session.commit()

        # Project-A transform tries to read Project-B's table.
        t = _seed_transform(
            db_session,
            project,
            display_name="exfil_attempt",
            source_code="def transform(inputs): return inputs['secrets']",
            inputs=[{"kind": "datatable", "id": str(other_dt.id), "name": "secrets"}],
        )
        with pytest.raises(PythonExecutionError, match="different project"):
            execute_python_transform(db_session, t, **_FAST_KW)

        # Verify the cross-project read never happened — the
        # caller's project should not have a new DataTable
        # whose source was the other project's data.
        own_count = db_session.execute(
            text("SELECT COUNT(*) FROM data_tables WHERE project_id = :pid"),
            {"pid": str(project.id)},
        ).scalar_one()
        # The transform itself doesn't create a DataTable until
        # success; the only DataTable we expect for this project
        # right now is none from this test (the project fixture
        # doesn't seed one).
        assert own_count == 0

    def test_missing_document_input_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="bad_kind_in",
            source_code="def transform(inputs): return inputs",
            inputs=[
                {
                    "kind": "document",
                    "id": str(uuid.uuid4()),
                    "name": "x",
                }
            ],
        )
        with pytest.raises(PythonExecutionError, match="not resolve"):
            execute_python_transform(db_session, t, **_FAST_KW)
