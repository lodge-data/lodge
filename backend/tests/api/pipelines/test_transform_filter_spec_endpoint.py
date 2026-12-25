"""Endpoint tests for creating transforms from filter specs."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.pipelines.transform_filter_spec_test_helpers import seed_datatable

pytestmark = pytest.mark.integration


class TestEndpoint:
    def test_create_201(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = seed_datatable(db_session, project)
        res = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-filter-spec",
            json={
                "display_name": "filtered_people",
                "spec": {
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {"column": "age", "operator": "ge", "value": 18},
                    ],
                },
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["kind"] == "sql"
        assert "FROM" in body["source_code"]
        # Inputs wired via lineage.
        assert body["inputs"] == [{"name": "source", "kind": "datatable", "id": str(dt.id)}]

    def test_invalid_spec_422(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = seed_datatable(db_session, project)
        res = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-filter-spec",
            json={
                "display_name": "bad_filter",
                "spec": {
                    "source_datatable_id": str(dt.id),
                    "filters": [{"column": "age", "operator": "BOGUS", "value": 1}],
                },
            },
        )
        assert res.status_code == 422

    def test_dup_display_name_409(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = seed_datatable(db_session, project)
        payload = {
            "display_name": "dup_name",
            "spec": {
                "source_datatable_id": str(dt.id),
                "filters": [],
            },
        }
        first = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-filter-spec",
            json=payload,
        )
        assert first.status_code == 201
        second = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-filter-spec",
            json=payload,
        )
        assert second.status_code == 409

    def test_compiled_transform_runs_via_run_endpoint(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        """End-to-end through the executor: create-from-spec,
        then POST /run, then assert the materialized output
        has the expected row count. Pins that the compiled SQL
        passes the executor's SELECT-only validation."""
        dt = seed_datatable(
            db_session,
            project,
            rows=[
                {"id": 1, "name": "alpha", "age": 25},
                {"id": 2, "name": "beta", "age": 17},
                {"id": 3, "name": "gamma", "age": 40},
            ],
        )
        create_res = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-filter-spec",
            json={
                "display_name": "adults_only",
                "spec": {
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {"column": "age", "operator": "ge", "value": 18},
                    ],
                },
            },
        )
        assert create_res.status_code == 201
        transform_id = create_res.json()["id"]
        run_res = admin_client.post(f"/api/transforms/{transform_id}/run")
        assert run_res.status_code == 201, run_res.text
        body = run_res.json()
        # Two rows match age >= 18.
        assert body["row_count"] == 2

    def test_non_member_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        normal_user,
        db_session: Session,
        project: Project,
    ) -> None:
        import backend.core.auth.tokens as tokens

        dt = seed_datatable(db_session, project)
        original_auth = admin_client.headers.get("Authorization")
        non_admin = tokens.issue_token_pair(normal_user).access_token
        admin_client.headers.update({"Authorization": f"Bearer {non_admin}"})
        try:
            res = admin_client.post(
                f"/api/projects/{project.id}/transforms/from-filter-spec",
                json={
                    "display_name": "stealth",
                    "spec": {
                        "source_datatable_id": str(dt.id),
                        "filters": [],
                    },
                },
            )
            assert res.status_code in (403, 404)
        finally:
            if original_auth is not None:
                admin_client.headers["Authorization"] = original_auth
            else:
                admin_client.headers.pop("Authorization", None)
