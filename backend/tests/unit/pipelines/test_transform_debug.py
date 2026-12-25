"""Unit tests for the transform debugger."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

from backend.core.transforms.debug import TransformDebugResult, debug_transform
from backend.models.transforms import Transform, TransformKind


def _mock_transform(kind: str, source_code: str = "SELECT 1 AS n") -> Transform:
    t = MagicMock(spec=Transform)
    t.id = uuid.uuid4()
    t.project_id = uuid.uuid4()
    t.kind = kind
    t.source_code = source_code
    t.tenant_id = None
    return t


class TestDebugDispatch:
    def test_unknown_kind_returns_error(self) -> None:
        session = MagicMock()
        t = _mock_transform("future_kind")
        result = debug_transform(session, t)
        assert result.error is not None

    def test_sql_kind_dispatches_to_sql_debug(self) -> None:
        session = MagicMock()
        t = _mock_transform(TransformKind.SQL.value)
        with patch(
            "backend.core.transforms.debug._debug_sql",
            return_value=TransformDebugResult(kind="sql"),
        ) as mock:
            debug_transform(session, t)
        mock.assert_called_once_with(session, t)

    def test_python_kind_dispatches_to_python_debug(self) -> None:
        session = MagicMock()
        t = _mock_transform(TransformKind.PYTHON.value)
        with patch(
            "backend.core.transforms.debug._debug_python",
            return_value=TransformDebugResult(kind="python"),
        ) as mock:
            debug_transform(session, t)
        mock.assert_called_once_with(session, t)


class TestDebugSQLValidation:
    def test_invalid_source_returns_error_not_exception(self) -> None:
        session = MagicMock()
        t = _mock_transform(TransformKind.SQL.value, source_code="DROP TABLE users")
        result = debug_transform(session, t)
        assert result.error is not None
        assert result.preview_rows == []

    def test_empty_source_returns_error(self) -> None:
        session = MagicMock()
        t = _mock_transform(TransformKind.SQL.value, source_code="")
        result = debug_transform(session, t)
        assert result.error is not None

    def test_multi_statement_returns_error(self) -> None:
        session = MagicMock()
        t = _mock_transform(TransformKind.SQL.value, source_code="SELECT 1; SELECT 2")
        result = debug_transform(session, t)
        assert result.error is not None


class TestTransformDebugResult:
    def test_default_fields(self) -> None:
        r = TransformDebugResult(kind="sql")
        assert r.preview_rows == []
        assert r.explain_plan is None
        assert r.captured_stdout is None
        assert r.error is None

    def test_error_result(self) -> None:
        r = TransformDebugResult(kind="sql", error="SQL execution failed")
        assert r.error == "SQL execution failed"
        assert r.preview_rows == []
