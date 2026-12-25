"""Integration tests for the project asset pin endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_datatable(db_session: Session, project: Project, name: str) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{name.lower()}",
        columns=[{"name": "id", "type": "INTEGER"}],
        row_count=0,
        source_filename=f"{name}.csv",
        status="active",
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)
    return table


class TestProjectAssetPins:
    def test_pin_creates_row_and_assigns_sort_order(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        first = _seed_datatable(db_session, project, "First")
        second = _seed_datatable(db_session, project, "Second")

        first_pin = admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(first.id)},
        )
        assert first_pin.status_code == 201, first_pin.text
        assert first_pin.json()["sort_order"] == 0

        second_pin = admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(second.id)},
        )
        assert second_pin.status_code == 201
        assert second_pin.json()["sort_order"] == 1

    def test_duplicate_pin_returns_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_datatable(db_session, project, "Once")
        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(table.id)},
        )
        again = admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(table.id)},
        )
        assert again.status_code == 409

    def test_unpin_removes_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_datatable(db_session, project, "Removed")
        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(table.id)},
        )

        delete_res = admin_client.delete(f"/api/projects/{project.id}/pins/datatable/{table.id}")
        assert delete_res.status_code == 204
        listed = admin_client.get(f"/api/projects/{project.id}/pins").json()
        assert listed == []

        again = admin_client.delete(f"/api/projects/{project.id}/pins/datatable/{table.id}")
        assert again.status_code == 404

    def test_patch_updates_sort_order(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_datatable(db_session, project, "Reordered")
        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(table.id)},
        )

        patched = admin_client.patch(
            f"/api/projects/{project.id}/pins/datatable/{table.id}",
            json={"sort_order": 7},
        )
        assert patched.status_code == 200
        assert patched.json()["sort_order"] == 7

    def test_descriptors_endpoint_returns_descriptors_in_pin_order(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        first = _seed_datatable(db_session, project, "Alpha")
        second = _seed_datatable(db_session, project, "Beta")

        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={
                "asset_kind": "datatable",
                "asset_id": str(first.id),
                "sort_order": 5,
            },
        )
        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={
                "asset_kind": "datatable",
                "asset_id": str(second.id),
                "sort_order": 1,
            },
        )

        res = admin_client.get(f"/api/projects/{project.id}/pins/descriptors")
        assert res.status_code == 200
        descriptors = res.json()
        # Beta has sort_order=1, comes first.
        assert [d["name"] for d in descriptors] == ["Beta", "Alpha"]
        assert all(d["kind"] == "datatable" for d in descriptors)

    def test_descriptors_skips_pins_to_deleted_assets(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        live = _seed_datatable(db_session, project, "Live")
        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(live.id)},
        )
        # Create a pin pointing at an asset id that doesn't exist —
        # simulates the row being hard-deleted after the pin was made.
        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(uuid.uuid4())},
        )

        descriptors = admin_client.get(f"/api/projects/{project.id}/pins/descriptors").json()
        assert [d["name"] for d in descriptors] == ["Live"]

    def test_non_member_access_returns_404(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        listed = user_client.get(f"/api/projects/{project.id}/pins")
        assert listed.status_code == 404

        created = user_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(uuid.uuid4())},
        )
        assert created.status_code == 404

    def test_pin_unpin_round_trip(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Confirms the basic round-trip via the admin (project-owner)
        # path. Member-role access via verify_project_access is not
        # supported in the current codebase — see tags.py for the
        # same constraint; if access broadens to project members,
        # add a dedicated viewer/editor test.
        table = _seed_datatable(db_session, project, "Roundtrip")

        created = admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(table.id)},
        )
        assert created.status_code == 201
        deleted = admin_client.delete(f"/api/projects/{project.id}/pins/datatable/{table.id}")
        assert deleted.status_code == 204

    def test_cross_project_pin_lookup_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        table = _seed_datatable(db_session, project, "Owned")
        admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "datatable", "asset_id": str(table.id)},
        )

        other_project_id = uuid.uuid4()
        res = admin_client.delete(f"/api/projects/{other_project_id}/pins/datatable/{table.id}")
        # verify_project_access fails first (project doesn't exist or
        # caller has no access), so the response is 404 from that gate.
        assert res.status_code == 404
