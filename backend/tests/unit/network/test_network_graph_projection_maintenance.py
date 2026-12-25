from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import backend.core.network.projections.materialization as projection_materialization
from backend.tests.support.recorded_sql import analyze_call, recorded_statement


class _ProjectionMaintenanceSession:
    def __init__(self, projected_rows: int) -> None:
        self.projected_rows = projected_rows
        self.statements: list[str] = []

    def execute(self, statement: Any, _params: dict[str, Any] | None = None) -> Any:
        sql = str(statement)
        self.statements.append(sql)
        return SimpleNamespace(scalar_one=lambda: self.projected_rows)


class _CommittedProjectionMaintenanceSession(_ProjectionMaintenanceSession):
    def __init__(self, projected_rows: int) -> None:
        super().__init__(projected_rows)
        self.commits = 0
        self.connection = _CommittedProjectionMaintenanceConnection(self.statements)

    def commit(self) -> None:
        self.commits += 1

    def get_bind(self) -> "_CommittedProjectionMaintenanceEngine":
        return _CommittedProjectionMaintenanceEngine(self.connection)


class _CommittedProjectionMaintenanceEngine:
    def __init__(self, connection: "_CommittedProjectionMaintenanceConnection") -> None:
        self.connection = connection
        self.engine = self

    def connect(self) -> "_CommittedProjectionMaintenanceConnection":
        return self.connection


class _CommittedProjectionMaintenanceConnection:
    dialect = SimpleNamespace(name="postgresql")

    def __init__(self, statements: list[str]) -> None:
        self.statements = statements

    def execution_options(self, **_kwargs: Any) -> "_CommittedProjectionMaintenanceConnection":
        return self

    def __enter__(self) -> "_CommittedProjectionMaintenanceConnection":
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        self.statements.append(recorded_statement(statement, params))


def test_committed_projection_maintenance_skips_small_projection_global_work() -> None:
    session = _CommittedProjectionMaintenanceSession(projected_rows=10)

    projection_materialization.maintain_committed_network_graph_projection_tables(
        session,  # type: ignore[arg-type]
        projection_id=uuid.uuid4(),
    )

    assert session.commits == 0
    assert len(session.statements) == 1
    assert "count(*)" in session.statements[0]
    assert all("VACUUM" not in statement for statement in session.statements)
    assert all("analyze" not in statement.lower() for statement in session.statements)


def test_committed_projection_maintenance_uses_known_projected_rows() -> None:
    session = _CommittedProjectionMaintenanceSession(projected_rows=50_000)

    projection_materialization.maintain_committed_network_graph_projection_tables(
        session,  # type: ignore[arg-type]
        projection_id=uuid.uuid4(),
        projected_rows=10,
    )

    assert session.commits == 0
    assert session.statements == []


def test_committed_projection_maintenance_analyzes_large_projection_without_vacuum() -> None:
    session = _CommittedProjectionMaintenanceSession(projected_rows=50_000)

    projection_materialization.maintain_committed_network_graph_projection_tables(
        session,  # type: ignore[arg-type]
        projection_id=uuid.uuid4(),
    )

    # Post-commit maintenance owns an AUTOCOMMIT connection of its own, so it
    # must leave the caller's transaction alone.
    assert session.commits == 0
    statements = [statement.strip() for statement in session.statements]
    # Both bounds are set before any ANALYZE: the lock bound keeps this off
    # writers, the statement bound has to fit ANALYZE's random-page sample.
    lock_bound = next(i for i, sql in enumerate(statements) if sql.startswith("SET lock_timeout"))
    statement_bound = next(
        i for i, sql in enumerate(statements) if sql.startswith("SET statement_timeout")
    )
    analyzes = [i for i, sql in enumerate(statements) if "lodge_analyze_table" in sql]
    assert [statements[i] for i in analyzes] == [
        analyze_call("network_graph_projection_nodes"),
        analyze_call("network_graph_projection_edges"),
    ]
    assert max(lock_bound, statement_bound) < min(analyzes)
    assert all("VACUUM" not in statement for statement in statements)


def test_committed_projection_maintenance_attempts_every_table_after_a_timeout() -> None:
    """A table that exhausts the statement bound must not cancel the next one."""

    from sqlalchemy.exc import OperationalError

    class _FailFirstAnalyzeConnection(_CommittedProjectionMaintenanceConnection):
        def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
            sql = recorded_statement(statement, params)
            self.statements.append(sql)
            if sql == analyze_call("network_graph_projection_nodes"):
                raise OperationalError("ANALYZE", {}, Exception("statement timeout"))

    session = _CommittedProjectionMaintenanceSession(200_000)
    session.connection = _FailFirstAnalyzeConnection(session.statements)

    completed = projection_materialization.maintain_committed_network_graph_projection_tables(
        session, projection_id=uuid.uuid4()
    )

    assert completed is False
    assert analyze_call("network_graph_projection_edges") in session.statements


def test_committed_projection_analyze_bound_allows_a_full_sample() -> None:
    """The statement bound must fit ANALYZE's random-page sample on a large table."""

    import backend.core.network.projections.materialization_tables as tables

    assert tables._COMMITTED_PROJECTION_ANALYZE_STATEMENT_TIMEOUT_MS >= 20_000
    assert tables._COMMITTED_PROJECTION_ANALYZE_LOCK_TIMEOUT_MS <= 1_000
