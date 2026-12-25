"""Integration tests for ``POST /api/transforms/{id}/debug``."""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms import Transform

pytestmark = pytest.mark.integration

_DEBUG_PATH = "backend.api.transforms.core.debug_transform"


def _create_transform(
    session: Session,
    project: Project,
    kind: str = "sql",
    source_code: str = "SELECT 1 AS n",
) -> Transform:

    t = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="test-debug-transform",
        kind=kind,
        source_code=source_code,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


class TestDebugEndpoint:
    def test_sql_debug_returns_preview_rows(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        from backend.core.transforms.debug import TransformDebugResult

        t = _create_transform(db_session, project)
        mock_result = TransformDebugResult(
            kind="sql",
            preview_rows=[{"n": 1}],
            explain_plan="Seq Scan (cost=0.00..1.01 rows=1)",
        )
        with patch(_DEBUG_PATH, return_value=mock_result):
            res = admin_client.post(f"/api/transforms/{t.id}/debug")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["kind"] == "sql"
        assert body["preview_rows"] == [{"n": 1}]
        assert body["explain_plan"] is not None
        assert body["error"] is None

    def test_debug_with_error_returns_200_with_error_field(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        from backend.core.transforms.debug import TransformDebugResult

        t = _create_transform(db_session, project)
        mock_result = TransformDebugResult(
            kind="sql",
            error="SQL execution failed; see server logs.",
        )
        with patch(_DEBUG_PATH, return_value=mock_result):
            res = admin_client.post(f"/api/transforms/{t.id}/debug")

        assert res.status_code == 200
        body = res.json()
        assert body["error"] == "SQL execution failed; see server logs."
        assert body["preview_rows"] == []

    def test_oversized_sql_reports_clear_error_not_500(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Debug reports validation failures in the ``error`` field (the
        endpoint contract), never as a bare 500."""
        from backend.core.transforms.sql import parse_limits

        monkeypatch.setattr(parse_limits, "MAX_SQL_TOKENS", 50)
        t = _create_transform(
            db_session,
            project,
            source_code="SELECT " + ", ".join(f"{i} AS c{i}" for i in range(60)),
        )

        res = admin_client.post(f"/api/transforms/{t.id}/debug")

        assert res.status_code == 200, res.text
        assert "too large to validate" in res.json()["error"]

    def test_missing_transform_returns_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/transforms/{uuid.uuid4()}/debug")
        assert res.status_code == 404

    def test_response_shape_complete(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        from backend.core.transforms.debug import TransformDebugResult

        t = _create_transform(db_session, project)
        with patch(_DEBUG_PATH, return_value=TransformDebugResult(kind="sql")):
            res = admin_client.post(f"/api/transforms/{t.id}/debug")

        body = res.json()
        assert set(body.keys()) == {
            "transform_id",
            "kind",
            "preview_rows",
            "explain_plan",
            "captured_stdout",
            "error",
        }
        assert body["transform_id"] == str(t.id)
