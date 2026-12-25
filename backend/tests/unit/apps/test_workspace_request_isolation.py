"""Regression tests for project-workspace request isolation and bounded paging."""

from __future__ import annotations

import inspect

import pytest
from sqlalchemy import Index, event
from sqlmodel import Session

from backend.api.projects.workspace import get_project_workspace
from backend.models.knowledge.entities import Entity
from backend.modules.assets import list_project_assets
from backend.tests.unit.apps.workspace_service_test_helpers import (
    _seed_heterogeneous_project,
)

pytestmark = pytest.mark.unit


def test_workspace_route_runs_sync_database_work_in_fastapi_threadpool() -> None:
    endpoint = inspect.unwrap(get_project_workspace)

    assert not inspect.iscoroutinefunction(endpoint), (
        "the workspace handler uses a synchronous SQLModel session and must remain "
        "a sync function so FastAPI runs it in the request threadpool"
    )


def test_entity_workspace_index_matches_default_page_order() -> None:
    index = next(
        candidate
        for candidate in Entity.__table__.indexes
        if candidate.name == "ix_entities_project_active_workspace_updated"
    )

    assert isinstance(index, Index)
    assert tuple(str(expression) for expression in index.expressions) == (
        "entities.project_id",
        "updated_at DESC",
        "entities.id",
    )
    assert str(index.dialect_options["postgresql"]["where"]) == "archived_at IS NULL"


def test_workspace_page_limits_each_kind_before_global_union(db_session: Session) -> None:
    project, _ = _seed_heterogeneous_project(db_session)
    statements: list[str] = []
    bind = db_session.get_bind()

    def capture_workspace_sql(
        _connection,
        _cursor,
        statement: str,
        _parameters,
        _context,
        _executemany,
    ) -> None:
        if "workspace_candidates" in statement:
            statements.append(statement)

    event.listen(bind, "before_cursor_execute", capture_workspace_sql)
    try:
        rows = list_project_assets(
            db_session,
            project.id,
            limit=2,
            include_asset_details=False,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture_workspace_sql)

    assert len(rows) == 2
    assert len(statements) == 1
    sql = statements[0]
    assert "entity_workspace_candidates" in sql
    assert "document_workspace_candidates" in sql
    # One bound per concrete kind plus the final global page bound. A single
    # LIMIT after the UNION would regress to scanning and sorting the project.
    assert sql.upper().count("LIMIT") > 2
