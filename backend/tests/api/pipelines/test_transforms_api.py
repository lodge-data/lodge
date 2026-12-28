"""Integration tests for /api/transforms."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.tests.api.pipelines.transforms_api_test_helpers import seed_input_datatable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestCreateTransform:
    def test_create_201_returns_read_payload(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "first_transform",
                "kind": "sql",
                "source_code": "SELECT 1 AS n",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["kind"] == "sql"
        assert body["display_name"] == "first_transform"
        assert body["version"] == 1
        assert body["output_asset_kind"] is None

    def test_untraced_python_is_warned_about_until_an_edit_names_its_rows(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        source = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "untraced_src"),
            rows=[{"id": 1}],
        )
        created = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "untraced",
                "kind": "python",
                "source_code": "def transform(inputs):\n    return inputs['src']\n",
                "inputs": [{"name": "src", "kind": "datatable", "id": str(source.id)}],
            },
        )
        assert created.status_code == 201, created.text
        (warning,) = created.json()["warnings"]
        assert "__lodge_row_sources" in warning

        edited = admin_client.patch(
            f"/api/transforms/{created.json()['id']}",
            json={
                "source_code": (
                    "def transform(inputs):\n"
                    "    return inputs['src'].assign(__lodge_row_sources='[]')\n"
                )
            },
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["id"] == created.json()["id"]
        assert edited.json()["warnings"] == []

    def test_duplicate_name_within_project_returns_409(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        payload = {
            "project_id": str(project.id),
            "display_name": "dupe_test",
            "kind": "sql",
            "source_code": "SELECT 1",
        }
        admin_client.post("/api/transforms", json=payload)
        res = admin_client.post("/api/transforms", json=payload)
        assert res.status_code == 409
        assert "already exists" in res.json()["detail"]

    def test_default_transform_names_are_auto_numbered(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        payload = {
            "project_id": str(project.id),
            "display_name": "Untitled SQL transform",
            "kind": "sql",
            "source_code": "SELECT 1",
        }

        first = admin_client.post("/api/transforms", json=payload)
        second = admin_client.post("/api/transforms", json=payload)
        third = admin_client.post("/api/transforms", json=payload)

        assert first.status_code == 201, first.text
        assert second.status_code == 201, second.text
        assert third.status_code == 201, third.text
        assert first.json()["display_name"] == "Untitled SQL transform"
        assert second.json()["display_name"] == "Untitled SQL transform 2"
        assert third.json()["display_name"] == "Untitled SQL transform 3"

    def test_unknown_kind_rejected_422(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "bad_kind",
                "kind": "ruby",
                "source_code": "puts 1",
            },
        )
        assert res.status_code == 422

    def test_missing_input_asset_rejected_422(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "missing_input",
                "kind": "python",
                "source_code": "def transform(inputs): return inputs['src']",
                "inputs": [
                    {
                        "kind": "datatable",
                        "id": str(uuid.uuid4()),
                        "name": "src",
                    }
                ],
            },
        )
        assert res.status_code == 422
        assert "inputs[0]" in res.json()["detail"]

    def test_cross_project_input_asset_rejected_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        other = Project(
            id=uuid.uuid4(),
            name="other-create",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        other_dt = DataTable(
            id=uuid.uuid4(),
            project_id=other.id,
            display_name="other-upstream",
            pg_table_name=build_data_table_name(other.id, "other_upstream"),
            columns=[{"name": "id", "type": "INTEGER"}],
            row_count=0,
            source_filename="other.csv",
        )
        db_session.add(other_dt)
        db_session.commit()

        res = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "cross_project_input",
                "kind": "python",
                "source_code": "def transform(inputs): return inputs['src']",
                "inputs": [
                    {
                        "kind": "datatable",
                        "id": str(other_dt.id),
                        "name": "src",
                    }
                ],
            },
        )
        assert res.status_code == 422
        assert "inputs[0]" in res.json()["detail"]

    def test_unknown_input_kind_rejected_422(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/transforms",
            json={
                "project_id": str(project.id),
                "display_name": "bad_input_kind",
                "kind": "python",
                "source_code": "def transform(inputs): return inputs['src']",
                "inputs": [
                    {
                        "kind": "warehouse_table",
                        "id": str(uuid.uuid4()),
                        "name": "src",
                    }
                ],
            },
        )
        assert res.status_code == 422
        assert "known AssetKind" in res.json()["detail"]


class TestGetTransform:
    def test_get_200(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="for_get",
            kind="sql",
            source_code="SELECT 1",
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.get(f"/api/transforms/{t.id}")
        assert res.status_code == 200
        assert res.json()["id"] == str(t.id)

    def test_missing_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/transforms/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_non_owner_denied(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """The project fixture is owned by admin_user; the
        ``user_client`` (normal_user) is NOT a project member.
        Reading the transform should be denied."""
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="private",
            kind="sql",
            source_code="SELECT 1",
        )
        db_session.add(t)
        db_session.commit()
        res = user_client.get(f"/api/transforms/{t.id}")
        # verify_project_access raises 403 for non-owner non-admin.
        assert res.status_code in (403, 404)


class TestTransformInputIssues:
    def test_returns_empty_for_valid_inputs(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input_datatable(
            db_session,
            project,
            pg_name=build_data_table_name(project.id, "upstream_ok"),
            rows=[{"id": 1, "label": "a"}],
        )
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="ok",
            kind="sql",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "upstream"}],
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.get(f"/api/transforms/{t.id}/input-issues")
        assert res.status_code == 200, res.text
        assert res.json() == []

    def test_returns_missing_issue_when_upstream_deleted(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        bogus_id = uuid.uuid4()
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="orphan",
            kind="sql",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(bogus_id), "name": "ghost"}],
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.get(f"/api/transforms/{t.id}/input-issues")
        assert res.status_code == 200, res.text
        body = res.json()
        assert len(body) == 1
        assert body[0]["index"] == 0
        assert body[0]["code"] == "missing"

    def test_collects_multiple_issues_in_one_response(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Two missing references should both surface, not just the first.
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="multi",
            kind="sql",
            source_code="SELECT 1",
            inputs=[
                {"kind": "datatable", "id": str(uuid.uuid4()), "name": "a"},
                {"kind": "datatable", "id": str(uuid.uuid4()), "name": "b"},
            ],
        )
        db_session.add(t)
        db_session.commit()

        res = admin_client.get(f"/api/transforms/{t.id}/input-issues")
        assert res.status_code == 200, res.text
        body = res.json()
        assert [issue["index"] for issue in body] == [0, 1]
        assert all(issue["code"] == "missing" for issue in body)
