"""Executor validation tests for compiled transform filter specs."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.transforms.filter_spec import compile_filter_spec
from backend.tests.api.pipelines.transform_filter_spec_test_helpers import seed_datatable

pytestmark = pytest.mark.integration


class TestCompiledSqlIsAcceptedByExecutor:
    """Every compiled SQL must pass the executor's SELECT-only
    validator. Pin this directly without going through /run
    so a later executor refactor doesn't accidentally tighten
    a regex past what the compiler emits."""

    def test_validator_accepts_simple_filter(self, db_session: Session, project: Project) -> None:
        from backend.core.transforms.execution.sql import _validate_select_only

        dt = seed_datatable(db_session, project)
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "filters": [
                    {"column": "name", "operator": "eq", "value": "alice"},
                ],
            },
        )
        # Should not raise.
        _validate_select_only(result.sql)

    def test_validator_accepts_aggregation(self, db_session: Session, project: Project) -> None:
        from backend.core.transforms.execution.sql import _validate_select_only

        dt = seed_datatable(db_session, project)
        result = compile_filter_spec(
            db_session,
            project_id=project.id,
            spec={
                "source_datatable_id": str(dt.id),
                "group_by": ["name"],
                "aggregations": [
                    {"function": "count", "column": "*", "alias": "n"},
                ],
            },
        )
        _validate_select_only(result.sql)
