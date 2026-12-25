"""Tests for the rule evaluator dispatch + per-type handlers."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.support.owner_privileges import schema_owner
from backend.tests.unit.agent.quality_evaluator_helpers import *  # noqa: F403


class TestCustomSQLHandler:
    def _table(self, session: Session, project: Project, rows: list[dict]) -> DataTable:
        table = create_table_from_dataframe(
            session,
            project.id,
            f"custom-sql-{uuid.uuid4().hex[:6]}",
            pd.DataFrame(rows),
            source_filename="custom-sql.csv",
        )
        self._create_postgres_projection(session, table, rows)
        return table

    def _create_postgres_projection(
        self,
        session: Session,
        table: DataTable,
        rows: list[dict],
    ) -> None:
        columns = list(rows[0].keys())
        column_defs = []
        for column in columns:
            values = [row.get(column) for row in rows]
            column_type = (
                "BIGINT"
                if all(value is None or isinstance(value, int) for value in values)
                else "TEXT"
            )
            column_defs.append(f'"{column}" {column_type}')
        with schema_owner(session):
            session.execute(
                text(f'CREATE TABLE "{table.pg_table_name}" ({", ".join(column_defs)})')
            )
        for row in rows:
            column_sql = ", ".join(f'"{column}"' for column in columns)
            value_sql = ", ".join(f":value_{index}" for index, _column in enumerate(columns))
            params = {f"value_{index}": row.get(column) for index, column in enumerate(columns)}
            session.execute(
                text(f'INSERT INTO "{table.pg_table_name}" ({column_sql}) VALUES ({value_sql})'),
                params,
            )
        session.commit()

    def _rule(
        self, *, config: dict, asset_kind: AssetKind = AssetKind.DATATABLE
    ) -> DataQualityRule:
        return create_rule_model(asset_kind=asset_kind, rule_type="custom_sql", config=config)

    def test_pass_when_query_returns_zero_violation_rows(
        self, db_session: Session, project: Project
    ) -> None:
        table = self._table(
            db_session,
            project,
            [{"id": 1, "email": "a@example.com"}, {"id": 2, "email": "b@example.com"}],
        )
        rule = self._rule(
            config={
                "sql": f'SELECT id FROM "{table.pg_table_name}" WHERE email IS NULL',
            }
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_custom_sql(db_session, rule, table)  # noqa: SLF001

        assert result.outcome == "pass"
        assert result.metric is not None
        assert result.metric["violation_count"] == 0
        assert result.metric["violation_sample"] == []
        assert "sql" not in result.metric
        assert len(result.metric["sql_sha256"]) == 64

    def test_fail_when_query_returns_violation_rows(
        self, db_session: Session, project: Project
    ) -> None:
        table = self._table(
            db_session,
            project,
            [{"id": 1, "email": "a@example.com"}, {"id": 2, "email": None}],
        )
        rule = self._rule(
            config={
                "sql": f'SELECT id, email FROM "{table.pg_table_name}" WHERE email IS NULL',
            }
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_custom_sql(db_session, rule, table)  # noqa: SLF001

        assert result.outcome == "fail"
        assert result.metric is not None
        assert result.metric["violation_count"] == 1
        assert result.metric["violation_sample"] == [{"id": 2, "email": None}]
        assert "returned 1 violation rows" in (result.message or "")

    def test_rejects_dml_before_execution(self, db_session: Session, project: Project) -> None:
        table = self._table(db_session, project, [{"id": 1}])
        rule = self._rule(config={"sql": f'DELETE FROM "{table.pg_table_name}"'})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_custom_sql(db_session, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "DML" in (result.message or "") or "SELECT" in (result.message or "")

    def test_rejects_other_project_tables(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        source = self._table(db_session, project, [{"id": 1}])
        other_project = Project(name=f"other-{uuid.uuid4()}", owner_id=admin_user.id)
        db_session.add(other_project)
        db_session.commit()
        db_session.refresh(other_project)
        other = self._table(db_session, other_project, [{"id": 2}])
        rule = self._rule(config={"sql": f'SELECT id FROM "{other.pg_table_name}"'})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_custom_sql(db_session, rule, source)  # noqa: SLF001

        assert result.outcome == "error"
        assert "not accessible" in (result.message or "")

    def test_rejects_denied_server_functions(self, db_session: Session, project: Project) -> None:
        table = self._table(db_session, project, [{"id": 1}])
        rule = self._rule(
            config={"sql": f"SELECT pg_read_file('/etc/passwd') FROM \"{table.pg_table_name}\""}
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_custom_sql(db_session, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "pg_read_file" in (result.message or "")

    def test_timeout_returns_clean_error(self, db_session: Session, project: Project) -> None:
        table = self._table(db_session, project, [{"id": 1}])
        rule = self._rule(
            config={
                "sql": f'SELECT pg_sleep(5) FROM "{table.pg_table_name}"',
                "timeout_ms": 100,
            }
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_custom_sql(db_session, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert result.metric is not None
        assert result.metric["timeout_ms"] == 100

        # The savepoint kept the session usable for recording the quality run.
        assert db_session.execute(text("SELECT 1")).scalar_one() == 1

    def test_wrong_kind_errors(self) -> None:
        rule = self._rule(
            asset_kind=AssetKind.DOCUMENT,
            config={"sql": "SELECT 1"},
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_custom_sql(None, rule, object())  # noqa: SLF001

        assert result.outcome == "error"
        assert "only applies to datatables" in (result.message or "")


class TestEvaluatorDispatch:
    def test_evaluator_catches_unexpected_exceptions(
        self, db_session: Session, project: Project
    ) -> None:
        """A bug in one handler must not kill the evaluator loop — we
        record error + message instead of propagating."""
        import backend.modules.quality.evaluator as ev_mod

        def _broken(session, rule, asset):  # noqa: ARG001
            raise RuntimeError("planted failure")

        t = _table(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="broken",
            rule_type="not_null",
        )
        db_session.commit()

        original = ev_mod.HANDLERS["not_null"]
        ev_mod.HANDLERS["not_null"] = _broken
        try:
            run = evaluate_rule(db_session, rule)
            db_session.commit()
        finally:
            ev_mod.HANDLERS["not_null"] = original
        assert run.outcome == "error"
        assert "planted failure" in (run.message or "")

    def test_entity_not_null_uses_mention_count(
        self, db_session: Session, project: Project
    ) -> None:
        ent = Entity(
            project_id=project.id,
            canonical_name="MentionCo",
            entity_type="organization",
            mention_count=7,
        )
        db_session.add(ent)
        db_session.commit()
        db_session.refresh(ent)

        rule = create_rule(
            db_session,
            asset_kind=AssetKind.ENTITY,
            asset_id=ent.id,
            name="ent-nn",
            rule_type="not_null",
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "pass"
        assert run.metric == {"size": 7}
