"""Compiler happy-path tests for transform filter specs."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.transforms.filter_spec import compile_filter_spec
from backend.tests.api.pipelines.transform_filter_spec_test_helpers import seed_datatable

pytestmark = pytest.mark.integration


class TestCompilerHappyPath:
    def test_simple_filter_compiles(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "filters": [
                    {"column": "age", "operator": "ge", "value": 18},
                ],
                "limit": 100,
            },
        )
        assert "SELECT *" in result.sql
        assert f'FROM "{dt.pg_table_name}"' in result.sql
        assert '"age" >= 18' in result.sql
        assert "LIMIT 100" in result.sql
        # Inputs descriptor for lineage.
        assert result.inputs == [{"name": "source", "kind": "datatable", "id": str(dt.id)}]

    def test_aggregation_compiles(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "group_by": ["name"],
                "aggregations": [
                    {"function": "count", "column": "*", "alias": "n"},
                    {"function": "avg", "column": "age", "alias": "avg_age"},
                ],
            },
        )
        assert '"name", COUNT(*) AS "n", AVG("age") AS "avg_age"' in result.sql
        assert 'GROUP BY "name"' in result.sql

    def test_string_value_escapes_quote(self, db_session: Session, project: Project) -> None:
        """Filter values with single quotes must be escaped via
        Postgres's E'...\\'...' syntax - never landed raw into
        the SQL string."""
        dt = seed_datatable(db_session, project)
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "filters": [
                    {"column": "name", "operator": "eq", "value": "O'Brien"},
                ],
            },
        )
        assert "E'O\\'Brien'" in result.sql
        # Crucially, the bare value must NOT appear in the SQL.
        assert "'O'Brien'" not in result.sql

    def test_in_operator_compiles(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "filters": [
                    {
                        "column": "name",
                        "operator": "in",
                        "value": ["alice", "bob"],
                    }
                ],
            },
        )
        assert "\"name\" IN (E'alice', E'bob')" in result.sql

    def test_is_null_operator_compiles(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "filters": [
                    {"column": "name", "operator": "is_null"},
                ],
            },
        )
        assert '"name" IS NULL' in result.sql

    def test_compiled_sql_runs_against_real_table(
        self, db_session: Session, project: Project
    ) -> None:
        """End-to-end: compile a spec and execute the resulting
        SQL against the seeded Postgres table. Pins that the
        compiler produces actually-runnable queries."""
        dt = seed_datatable(
            db_session,
            project,
            rows=[
                {"id": 1, "name": "Alice", "age": 30},
                {"id": 2, "name": "Bob", "age": 17},
                {"id": 3, "name": "Carol", "age": 45},
            ],
        )
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "filters": [
                    {"column": "age", "operator": "ge", "value": 18},
                ],
            },
        )
        rows = list(db_session.execute(text(result.sql)).all())
        assert len(rows) == 2
        names = {r[1] for r in rows}
        assert names == {"Alice", "Carol"}
