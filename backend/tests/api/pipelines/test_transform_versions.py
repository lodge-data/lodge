"""Tests for transform version history + rollback."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.security.sql_safety import build_data_table_name
from backend.models.assets.provenance_operations import ProvenanceOperation
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.models.transforms.tests import TransformTest
from backend.modules.versions.snapshots.transform import build_transform_snapshot
from backend.tests.api.pipelines.transform_versions_api_helpers import seed_transform_via_api, versions_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestSnapshotShape:
    def test_build_snapshot_captures_authored_fields(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The snapshot dict carries every field the restore
        helper reads — pin so a future model change doesn't
        silently drop a field from the snapshot without the
        restore picking up the divergence."""
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="snap_shape",
            kind="sql",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(uuid.uuid4())}],
            schedule_cron="*/5 * * * *",
            auto_rerun_on_upstream=True,
            description="probe",
        )
        snap = build_transform_snapshot(t)
        assert snap["display_name"] == "snap_shape"
        assert snap["description"] == "probe"
        assert snap["kind"] == "sql"
        assert snap["source_code"] == "SELECT 1"
        assert snap["output"] == {"asset_kind": None, "asset_id": None}
        assert snap["schedule_cron"] == "*/5 * * * *"
        assert snap["auto_rerun_on_upstream"] is True
        assert len(snap["inputs"]) == 1
        assert snap["tests"] == []

    def test_build_snapshot_captures_diff_safe_test_summary(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="snap_tests",
            kind="sql",
            source_code="SELECT 1",
            output_asset_kind="datatable",
            output_asset_id=uuid.uuid4(),
        )
        test = TransformTest(
            id=uuid.uuid4(),
            transform_id=t.id,
            name="row_count",
            description="pins shape",
            fixture_inputs={"source": [{"secret": "input-row"}]},
            expected_output=[{"secret": "expected-row"}],
            last_actual_output=[{"secret": "actual-row"}],
            last_error="sensitive stack",
            last_outcome="fail",
        )

        snap = build_transform_snapshot(t, tests=[test])

        assert snap["output"]["asset_kind"] == "datatable"
        assert snap["output"]["asset_id"] == str(t.output_asset_id)
        assert snap["tests"] == [
            {
                "name": "row_count",
                "description": "pins shape",
                "fixture_inputs": ["source"],
                "expected_row_count": 1,
                "last_outcome": "fail",
            }
        ]
        assert "input-row" not in str(snap)
        assert "expected-row" not in str(snap)
        assert "actual-row" not in str(snap)
        assert "sensitive stack" not in str(snap)

    def test_snapshot_excludes_derived_state(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """``output_asset_kind/id``, ``last_run_at``, ``version``,
        ``created_by`` MUST NOT appear in the snapshot — they
        are derived state or row identity that the restore
        path explicitly should not revert."""
        t = Transform(
            id=uuid.uuid4(),
            project_id=project.id,
            display_name="derived_excluded",
            kind="sql",
            source_code="SELECT 1",
        )
        snap = build_transform_snapshot(t)
        for forbidden in (
            "output_asset_kind",
            "output_asset_id",
            "last_run_at",
            "version",
            "created_by",
            "created_at",
            "last_error",
            "last_actual_output",
        ):
            assert forbidden not in snap


class TestCreateSnapshotsV1:
    def test_create_lands_v1_snapshot(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = uuid.UUID(body["id"])
        versions = versions_for(db_session, transform_id)
        assert len(versions) == 1
        assert versions[0].version_number == 1
        assert versions[0].label == "created"
        assert versions[0].snapshot["source_code"] == "SELECT 1"


class TestPatchEdits:
    def test_patch_bumps_version_and_snapshots(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]

        res = admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={"source_code": "SELECT 2"},
        )
        assert res.status_code == 200, res.text
        updated = res.json()
        assert updated["source_code"] == "SELECT 2"
        assert updated["version"] == 2

        provenance = db_session.exec(
            select(ProvenanceOperation).where(
                ProvenanceOperation.asset_id == uuid.UUID(transform_id),
                ProvenanceOperation.tool_name == "transform.patch",
            )
        ).one()
        assert provenance.operation_type == "user_edit"

        versions = versions_for(db_session, uuid.UUID(transform_id))
        assert len(versions) == 2
        assert versions[1].version_number == 2
        assert versions[1].label == "edit"
        assert versions[1].snapshot["source_code"] == "SELECT 2"

    def test_patch_no_change_does_not_bump_version(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """An empty PATCH (no field set) MUST NOT advance the
        optimistic-concurrency counter — that would silently
        invalidate every other writer's stale if_match_version."""
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]

        res = admin_client.patch(f"/api/transforms/{transform_id}", json={})
        assert res.status_code == 200
        assert res.json()["version"] == 1

        versions = versions_for(db_session, uuid.UUID(transform_id))
        assert len(versions) == 1  # only the v1 from create

    def test_patch_re_asserting_same_value_does_not_bump(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """A PATCH that re-sends the SAME value as what's already
        on the row MUST NOT count as a change. Without per-field
        equality checks, a client polling-and-redacting could
        repeatedly poison the version counter. Pin the equality
        skip across every editable field."""
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]

        # Re-assert source_code = "SELECT 1" (the current value).
        res = admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={
                "source_code": "SELECT 1",
                "auto_rerun_on_upstream": False,  # current value
            },
        )
        assert res.status_code == 200
        # Version still 1, no new snapshot.
        assert res.json()["version"] == 1
        versions = versions_for(db_session, uuid.UUID(transform_id))
        assert len(versions) == 1

    def test_if_match_version_conflict_409(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        """A stale if_match_version (someone else edited
        meanwhile) is rejected with 409. Pin so a future change
        that drops the optimistic-concurrency check ships a
        failing test before the silent-clobber bug reaches
        prod."""
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]
        # Land an edit (current version becomes 2).
        admin_client.patch(
            f"/api/transforms/{transform_id}",
            json={"source_code": "SELECT 2"},
        )
        # Caller still thinks it's at version=1.
        res = admin_client.patch(
            f"/api/transforms/{transform_id}?if_match_version=1",
            json={"source_code": "SELECT 3"},
        )
        assert res.status_code == 409
        assert "version=1" in res.json()["detail"]
        assert "current=2" in res.json()["detail"]

    def test_if_match_version_match_succeeds(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        transform_id = body["id"]
        res = admin_client.patch(
            f"/api/transforms/{transform_id}?if_match_version=1",
            json={"source_code": "SELECT 99"},
        )
        assert res.status_code == 200
        assert res.json()["version"] == 2

    def test_patch_invalid_cron_422(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        """Cron validator runs on PATCH too — a bad cron lands
        as 422 at the API boundary instead of crashing the
        scheduler later."""
        body = seed_transform_via_api(admin_client, project)
        res = admin_client.patch(
            f"/api/transforms/{body['id']}",
            json={"schedule_cron": "not a cron"},
        )
        assert res.status_code == 422

    def test_patch_cross_project_input_rejected_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        body = seed_transform_via_api(admin_client, project)
        other = Project(
            id=uuid.uuid4(),
            name="other-patch",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        other_dt = DataTable(
            id=uuid.uuid4(),
            project_id=other.id,
            display_name="other-upstream",
            pg_table_name=build_data_table_name(other.id, "patch_other_upstream"),
            columns=[{"name": "id", "type": "INTEGER"}],
            row_count=0,
            source_filename="other.csv",
        )
        db_session.add(other_dt)
        db_session.commit()

        res = admin_client.patch(
            f"/api/transforms/{body['id']}",
            json={
                "inputs": [
                    {
                        "name": "src",
                        "kind": "datatable",
                        "id": str(other_dt.id),
                    }
                ]
            },
        )

        assert res.status_code == 422
        assert "inputs[0]" in res.json()["detail"]
