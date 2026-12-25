"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestConnectorSyncRunsHistory:
    def test_returns_runs_in_descending_started_order(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
        connector: ConnectorConfig,
    ) -> None:
        from datetime import timedelta

        from backend.models.connectors.ingestion_jobs import IngestionJob

        base = datetime(2026, 5, 1, 9, 0, 0, tzinfo=timezone.utc)
        for i in range(3):
            job = IngestionJob(
                project_id=connector.project_id,
                started_by=admin_user.id,
                status="complete",
                job_type="connector_sync",
                connector_id=connector.id,
                total_files=10 + i,
                processed_files=8 + i,
                skipped_files=1,
                failed_files=1,
                started_at=base + timedelta(minutes=i * 5),
                completed_at=base + timedelta(minutes=i * 5, seconds=12),
            )
            db_session.add(job)
        db_session.commit()

        response = admin_client.get(f"/api/admin/connectors/{connector.id}/sync-runs")

        assert response.status_code == 200, response.text
        runs = response.json()
        assert len(runs) == 3
        # Most recent first.
        assert runs[0]["processed_files"] == 10
        assert runs[1]["processed_files"] == 9
        assert runs[2]["processed_files"] == 8
        assert all(r["duration_seconds"] == 12.0 for r in runs)
        assert all(r["status"] == "complete" for r in runs)

    def test_excludes_runs_for_other_connectors(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
        connector: ConnectorConfig,
    ) -> None:
        from backend.models.connectors.configs import ConnectorConfig as ConnectorModel
        from backend.models.connectors.ingestion_jobs import IngestionJob

        other_connector = ConnectorModel(
            project_id=connector.project_id,
            connector_type="arxiv",
            display_name="Other connector",
            credentials_encrypted="encrypted-placeholder",
            status="active",
        )
        db_session.add(other_connector)
        db_session.commit()
        db_session.refresh(other_connector)

        # Job for a different connector_id must not surface.
        db_session.add(
            IngestionJob(
                project_id=connector.project_id,
                started_by=admin_user.id,
                status="complete",
                job_type="connector_sync",
                connector_id=other_connector.id,
                total_files=1,
            )
        )
        # Pre-0143 job (connector_id NULL) shouldn't appear either.
        db_session.add(
            IngestionJob(
                project_id=connector.project_id,
                started_by=admin_user.id,
                status="complete",
                job_type="connector_sync",
                connector_id=None,
                total_files=1,
            )
        )
        db_session.commit()

        response = admin_client.get(f"/api/admin/connectors/{connector.id}/sync-runs")
        assert response.status_code == 200, response.text
        assert response.json() == []

    def test_failed_run_carries_ai_not_configured_code(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
        connector: ConnectorConfig,
    ) -> None:
        """A sync refused for unconnected AI tells the UI where to fix it.

        Both history reads expose the code; a failure with another cause and
        a completed run whose merged details still hold an old code do not.
        """
        from datetime import timedelta

        from backend.models.connectors.ingestion_jobs import IngestionJob

        base = datetime(2026, 11, 8, 9, 0, 0, tzinfo=timezone.utc)
        details = [
            ("failed", {"error_code": "ai_not_configured"}),
            ("failed", {"error_code": None}),
            ("complete", {"error_code": "ai_not_configured"}),
        ]
        for index, (status, result_details) in enumerate(details):
            db_session.add(
                IngestionJob(
                    project_id=connector.project_id,
                    started_by=admin_user.id,
                    status=status,
                    job_type="connector_sync",
                    connector_id=connector.id,
                    error_message="Connector sync failed" if status == "failed" else None,
                    result_details=result_details,
                    created_at=base - timedelta(minutes=index),
                    started_at=base - timedelta(minutes=index),
                    completed_at=base - timedelta(minutes=index) + timedelta(seconds=5),
                )
            )
        db_session.commit()

        for path in (
            f"/api/admin/connectors/{connector.id}/sync-runs",
            f"/api/connectors/{connector.id}/sync-runs",
        ):
            response = admin_client.get(path)

            assert response.status_code == 200, response.text
            codes = [run["error_code"] for run in response.json()]
            assert codes == ["ai_not_configured", None, None]

    def test_rejects_out_of_range_limit(
        self,
        admin_client: TestClient,
        connector: ConnectorConfig,
    ) -> None:
        # Aligns with the rest of the admin surface — out-of-range
        # values are rejected with a 422 instead of silently clamped.
        response = admin_client.get(f"/api/admin/connectors/{connector.id}/sync-runs?limit=99999")
        assert response.status_code == 422, response.text

    @pytest.mark.usefixtures("acting_admin")
    def test_includes_downstream_transform_runs(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
        connector: ConnectorConfig,
    ) -> None:
        """A ``transform_run`` node executed downstream of a sync surfaces
        on the matching sync row with its status, row_count, and (on
        failure) the captured error message — that's the operator view
        the feature exists for. Sync rows whose IngestionJob did not
        trigger any transform stay empty.
        """
        from datetime import timedelta

        from backend.models.connectors.ingestion_jobs import IngestionJob
        from backend.models.pipelines import (
            ManagedPipelineDefinition,
            ManagedPipelineNode,
            ManagedPipelineNodeType,
            ManagedPipelineRun,
            ManagedPipelineRunNode,
            ManagedPipelineRunStatus,
        )
        from backend.models.transforms import Transform, TransformKind

        base = datetime(2026, 5, 1, 9, 0, 0, tzinfo=timezone.utc)

        triggered_job = IngestionJob(
            project_id=connector.project_id,
            started_by=admin_user.id,
            status="complete",
            job_type="connector_sync",
            connector_id=connector.id,
            total_files=10,
            processed_files=10,
            started_at=base + timedelta(minutes=10),
            completed_at=base + timedelta(minutes=10, seconds=5),
        )
        untriggered_job = IngestionJob(
            project_id=connector.project_id,
            started_by=admin_user.id,
            status="complete",
            job_type="connector_sync",
            connector_id=connector.id,
            total_files=2,
            processed_files=2,
            started_at=base,
            completed_at=base + timedelta(seconds=3),
        )
        db_session.add_all([triggered_job, untriggered_job])
        db_session.flush()

        definition = ManagedPipelineDefinition(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            name="downstream pipeline",
            active_version=1,
        )
        db_session.add(definition)
        db_session.flush()
        transform_succeeded = Transform(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            display_name="Clean recruits",
            kind=TransformKind.SQL.value,
            source_code="SELECT 1",
        )
        transform_failed = Transform(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            display_name="Geocode rosters",
            kind=TransformKind.SQL.value,
            source_code="SELECT 1",
        )
        db_session.add_all([transform_succeeded, transform_failed])
        db_session.flush()
        succeeded_node = ManagedPipelineNode(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            definition_id=definition.id,
            project_id=connector.project_id,
            node_key="clean_recruits",
            node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
            display_name="Clean recruits",
            config={"transform_id": str(transform_succeeded.id)},
        )
        failed_node = ManagedPipelineNode(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            definition_id=definition.id,
            project_id=connector.project_id,
            node_key="geocode_rosters",
            node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
            display_name="Geocode rosters",
            config={"transform_id": str(transform_failed.id)},
        )
        db_session.add_all([succeeded_node, failed_node])
        db_session.flush()

        run = ManagedPipelineRun(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            definition_id=definition.id,
            definition_version=1,
            run_key=f"connector-completion:{uuid.uuid4()}",
            trigger_reason="connector_completion",
            status=ManagedPipelineRunStatus.FAILED.value,
            input_fingerprints={
                "completed_connector_id": str(connector.id),
                "completed_ingestion_job_id": str(triggered_job.id),
            },
            started_at=base + timedelta(minutes=10, seconds=6),
            completed_at=base + timedelta(minutes=10, seconds=20),
        )
        db_session.add(run)
        db_session.flush()
        db_session.add_all(
            [
                ManagedPipelineRunNode(
                    id=uuid.uuid4(),
                    tenant_id=connector.tenant_id,
                    run_id=run.id,
                    definition_id=definition.id,
                    node_id=succeeded_node.id,
                    project_id=connector.project_id,
                    node_key="clean_recruits",
                    node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
                    status=ManagedPipelineRunStatus.SUCCEEDED.value,
                    attempt_count=1,
                    counts={"row_count": 1234},
                    started_at=base + timedelta(minutes=10, seconds=7),
                    completed_at=base + timedelta(minutes=10, seconds=12),
                ),
                ManagedPipelineRunNode(
                    id=uuid.uuid4(),
                    tenant_id=connector.tenant_id,
                    run_id=run.id,
                    definition_id=definition.id,
                    node_id=failed_node.id,
                    project_id=connector.project_id,
                    node_key="geocode_rosters",
                    node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
                    status=ManagedPipelineRunStatus.FAILED.value,
                    attempt_count=2,
                    error_samples=[{"message": "geocoder rate limit exceeded"}],
                    started_at=base + timedelta(minutes=10, seconds=13),
                    completed_at=base + timedelta(minutes=10, seconds=18),
                ),
            ]
        )
        db_session.commit()

        response = admin_client.get(f"/api/admin/connectors/{connector.id}/sync-runs")
        assert response.status_code == 200, response.text
        runs = response.json()
        assert len(runs) == 2

        by_job = {row["job_id"]: row for row in runs}
        triggered_row = by_job[str(triggered_job.id)]
        bare_row = by_job[str(untriggered_job.id)]
        assert bare_row["downstream_transform_runs"] == []

        downstream = triggered_row["downstream_transform_runs"]
        assert {item["node_key"] for item in downstream} == {
            "clean_recruits",
            "geocode_rosters",
        }
        by_key = {item["node_key"]: item for item in downstream}
        succeeded = by_key["clean_recruits"]
        assert succeeded["status"] == "succeeded"
        assert succeeded["row_count"] == 1234
        assert succeeded["transform_name"] == "Clean recruits"
        assert succeeded["error_message"] is None
        assert succeeded["pipeline_name"] == "downstream pipeline"
        assert succeeded["attempt_count"] == 1

        failed = by_key["geocode_rosters"]
        assert failed["status"] == "failed"
        assert failed["row_count"] is None
        assert failed["error_message"] == "geocoder rate limit exceeded"
        assert failed["attempt_count"] == 2
