"""Integration tests for running transform test fixtures."""

from __future__ import annotations

import textwrap

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.pipelines.transform_test_api_helpers import (
    PYTHON_FILTER_EVENS,
    PYTHON_IDENTITY,
    seed_transform,
)

pytestmark = pytest.mark.integration


class TestRun:
    """End-to-end runs against the subprocess sandbox."""

    def test_passing_run_persists_pass_outcome(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(
            db_session,
            project,
            source_code=PYTHON_FILTER_EVENS,
        )
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "pass",
                "fixture_inputs": {
                    "src": [
                        {"id": 1, "label": "a"},
                        {"id": 2, "label": "b"},
                        {"id": 3, "label": "c"},
                        {"id": 4, "label": "d"},
                    ]
                },
                "expected_output": [
                    {"id": 2, "label": "b"},
                    {"id": 4, "label": "d"},
                ],
            },
        ).json()
        res = admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["last_outcome"] == "pass"
        assert body["last_error"] is None
        assert body["last_run_at"] is not None
        assert body["last_actual_output"] is not None
        assert len(body["last_actual_output"]) == 2

    def test_failing_run_persists_fail_outcome_with_diff(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(
            db_session,
            project,
            source_code=PYTHON_FILTER_EVENS,
        )
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "fail",
                "fixture_inputs": {
                    "src": [
                        {"id": 1, "label": "a"},
                        {"id": 2, "label": "b"},
                    ]
                },
                "expected_output": [
                    {"id": 1, "label": "a"},
                    {"id": 2, "label": "b"},
                ],
            },
        ).json()
        res = admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["last_outcome"] == "fail"
        assert body["last_error"] is None
        assert body["last_actual_output"] is not None

    def test_sql_kind_returns_error_outcome(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(
            db_session,
            project,
            kind="sql",
            source_code="SELECT * FROM src",
        )
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "sql-not-supported",
                "fixture_inputs": {"src": []},
                "expected_output": [],
            },
        ).json()
        res = admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["last_outcome"] == "error"
        assert body["last_error"] is not None
        assert "SQL" in body["last_error"]

    def test_run_persists_to_db_for_list_endpoint(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project, source_code=PYTHON_IDENTITY)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "snap",
                "fixture_inputs": {"src": [{"id": 1}]},
                "expected_output": [{"id": 1}],
            },
        ).json()
        admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run")
        db_session.expire_all()
        listed = admin_client.get(f"/api/transforms/{t.id}/tests").json()
        match = [row for row in listed if row["id"] == created["id"]]
        assert len(match) == 1
        assert match[0]["last_outcome"] == "pass"
        assert match[0]["last_run_at"] is not None


class TestRowComparison:
    def test_int_vs_float_compares_equal(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        source = textwrap.dedent(
            """
            def transform(inputs):
                df = inputs["src"].copy()
                df["id"] = df["id"].astype("float64")
                return df
            """
        ).strip()
        t = seed_transform(db_session, project, source_code=source)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "int-vs-float",
                "fixture_inputs": {"src": [{"id": 1}, {"id": 2}]},
                "expected_output": [{"id": 1}, {"id": 2}],
            },
        ).json()
        res = admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run").json()
        assert res["last_outcome"] == "pass", res

    def test_nested_dict_iteration_order_compares_equal(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        source = textwrap.dedent(
            """
            def transform(inputs):
                import pandas as pd
                return pd.DataFrame([
                    {"id": 1, "meta": {"b": 2, "a": 1}},
                    {"id": 2, "meta": {"b": 4, "a": 3}},
                ])
            """
        ).strip()
        t = seed_transform(db_session, project, source_code=source)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "nested-order",
                "fixture_inputs": {"src": [{"id": 0}]},
                "expected_output": [
                    {"id": 1, "meta": {"a": 1, "b": 2}},
                    {"id": 2, "meta": {"a": 3, "b": 4}},
                ],
            },
        ).json()
        res = admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run").json()
        assert res["last_outcome"] == "pass", res
