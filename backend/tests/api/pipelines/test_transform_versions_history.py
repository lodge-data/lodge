"""Tests for transform version listing, reads, and diffs."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.models.transforms.tests import TransformTest
from backend.tests.api.pipelines.transform_versions_api_helpers import (
    seed_transform_via_api,
    versions_for,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestVersionList:
    def test_manual_checkpoint_endpoint_creates_labeled_snapshot(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)

        res = admin_client.post(
            f"/api/transforms/{body['id']}/versions",
            json={"label": "pre-review"},
        )

        assert res.status_code == 201, res.text
        created = res.json()
        assert created["version_number"] == 2
        assert created["label"] == "pre-review"
        versions = versions_for(db_session, uuid.UUID(body["id"]))
        assert [v.label for v in versions] == ["created", "pre-review"]
        assert versions[1].snapshot["source_code"] == "SELECT 1"

    def test_list_returns_newest_first_summaries(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]
        for i in range(3):
            admin_client.patch(
                f"/api/transforms/{transform_id}",
                json={"source_code": f"SELECT {i + 2}"},
            )

        res = admin_client.get(f"/api/transforms/{transform_id}/versions")
        assert res.status_code == 200
        rows = res.json()
        assert len(rows) == 4
        version_numbers = [r["version_number"] for r in rows]
        assert version_numbers == sorted(version_numbers, reverse=True)

    def test_count_endpoint(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        admin_client.patch(
            f"/api/transforms/{body['id']}",
            json={"source_code": "SELECT 2"},
        )
        res = admin_client.get(f"/api/transforms/{body['id']}/versions/count")
        assert res.status_code == 200
        assert res.json()["count"] == 2


class TestVersionRead:
    def test_read_full_snapshot(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        list_res = admin_client.get(f"/api/transforms/{body['id']}/versions").json()
        v_id = list_res[0]["id"]
        res = admin_client.get(f"/api/transforms/{body['id']}/versions/{v_id}")
        assert res.status_code == 200
        snap = res.json()["snapshot"]
        assert snap["source_code"] == "SELECT 1"

    def test_cross_transform_url_swap_404(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        a = seed_transform_via_api(admin_client, project, display_name="a")
        b = seed_transform_via_api(admin_client, project, display_name="b")
        b_versions = admin_client.get(f"/api/transforms/{b['id']}/versions").json()
        b_v_id = b_versions[0]["id"]
        res = admin_client.get(f"/api/transforms/{a['id']}/versions/{b_v_id}")
        assert res.status_code == 404


class TestVersionDiff:
    def test_diff_reports_source_inputs_output_config_and_tests(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = uuid.UUID(body["id"])
        v1 = admin_client.get(f"/api/transforms/{transform_id}/versions").json()[0]
        upstream = DataTable(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            display_name="diff upstream",
            pg_table_name=build_data_table_name(project.id, "diff_upstream"),
            columns=[{"name": "value", "type": "INTEGER"}],
            row_count=0,
            source_filename="diff.csv",
        )
        db_session.add(upstream)
        db_session.commit()

        patch_res = admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={
                "source_code": "SELECT value FROM upstream",
                "inputs": [
                    {
                        "name": "upstream",
                        "kind": "datatable",
                        "id": str(upstream.id),
                    }
                ],
                "schedule_cron": "*/15 * * * *",
            },
        )
        assert patch_res.status_code == 200, patch_res.text

        transform = db_session.get(Transform, transform_id)
        assert transform is not None
        transform.output_asset_kind = "datatable"
        transform.output_asset_id = uuid.uuid4()
        db_session.add(
            TransformTest(
                id=uuid.uuid4(),
                transform_id=transform_id,
                tenant_id=project.tenant_id,
                name="shape smoke",
                fixture_inputs={"upstream": [{"value": 1}]},
                expected_output=[{"value": 1}],
            )
        )
        db_session.add(transform)
        db_session.flush()

        v3_res = admin_client.post(
            f"/api/transforms/{transform_id}/versions",
            json={"label": "diff-ready"},
        )
        assert v3_res.status_code == 201, v3_res.text
        v3 = v3_res.json()

        res = admin_client.get(
            f"/api/transforms/{transform_id}/versions/{v1['id']}/diff/{v3['id']}"
        )
        assert res.status_code == 200, res.text
        diff = res.json()["diff"]
        scalar_paths = {change["path"] for change in diff["scalar_changes"]}
        assert "source_code" in scalar_paths
        assert "schedule_cron" in scalar_paths
        assert "output.asset_kind" in scalar_paths
        assert "output.asset_id" in scalar_paths
        list_paths = {entry["path"]: entry for entry in diff["named_list_diffs"]}
        assert list_paths["inputs"]["added"][0]["name"] == "upstream"
        assert list_paths["tests"]["added"][0]["name"] == "shape smoke"

    def test_diff_cross_transform_url_swap_404(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        a = seed_transform_via_api(admin_client, project, display_name="da")
        b = seed_transform_via_api(admin_client, project, display_name="db")
        a_version = admin_client.get(f"/api/transforms/{a['id']}/versions").json()[0]
        b_version = admin_client.get(f"/api/transforms/{b['id']}/versions").json()[0]

        res = admin_client.get(
            f"/api/transforms/{a['id']}/versions/{a_version['id']}/diff/{b_version['id']}"
        )

        assert res.status_code == 404
