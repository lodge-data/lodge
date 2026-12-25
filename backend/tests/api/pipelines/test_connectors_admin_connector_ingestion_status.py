"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestAdminConnectorIngestionStatus:
    def test_get_admin_connector_returns_enriched_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ):
        connector.last_sync_summary = {
            "reconciliation": {"renamed": 2},
        }
        db_session.add(connector)
        db_session.commit()

        response = admin_client.get(f"/api/admin/connectors/{connector.id}")

        assert response.status_code == 200, response.text
        row = response.json()
        assert row["id"] == str(connector.id)
        assert row["project_id"] == str(connector.project_id)
        assert row["project_name"]
        assert row["display_name"] == connector.display_name
        assert row["last_sync_summary"] == {
            "reconciliation": {"renamed": 2},
        }
        assert row["ingestion_status"]["failed_processing"] == 0

    def test_get_admin_connector_returns_404_for_missing_id(
        self,
        admin_client: TestClient,
    ):
        response = admin_client.get(f"/api/admin/connectors/{uuid.uuid4()}")

        assert response.status_code == 404, response.text

    def test_admin_connector_row_exposes_permission_drift_kind(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ):
        connector.status = "error"
        connector.last_error_kind = "permission_drift"
        connector.last_error_at = datetime(2026, 5, 1, 9, 15, 0, tzinfo=timezone.utc)
        db_session.add(connector)
        db_session.commit()

        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["status"] == "error"
        assert row["last_error_kind"] == "permission_drift"
        assert row["last_error_at"] is not None

    def test_admin_connector_row_surfaces_last_failed_job_error_message(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
        admin_user,
    ):
        """When a connector has a recent failed IngestionJob, the
        ``last_error_message`` field on the AdminConnectorRow exposes
        the truncated error text so the operator can read the actual
        upstream rejection -- not just the categorical kind label."""
        from backend.models.connectors.ingestion_jobs import IngestionJob

        older_failure = IngestionJob(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            started_by=admin_user.id,
            connector_id=connector.id,
            job_type="connector_sync",
            status="failed",
            error_message="HTTP 500 Internal Server Error",
            completed_at=datetime(2026, 5, 1, 9, 0, 0, tzinfo=timezone.utc),
        )
        latest_failure = IngestionJob(
            id=uuid.uuid4(),
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            started_by=admin_user.id,
            connector_id=connector.id,
            job_type="connector_sync",
            status="failed",
            error_message="HTTP 401 Unauthorized: this endpoint requires Pro",
            completed_at=datetime(2026, 5, 1, 9, 30, 0, tzinfo=timezone.utc),
        )
        db_session.add_all([older_failure, latest_failure])
        db_session.commit()

        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["last_error_message"] == latest_failure.error_message

    def test_admin_connector_row_surfaces_last_failed_job_code(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
        admin_user,
    ):
        """The last failed sync's ``ai_not_configured`` code reaches the row,
        so the pipeline inspector can offer AI settings next to the error."""
        from backend.models.connectors.ingestion_jobs import IngestionJob

        db_session.add(
            IngestionJob(
                id=uuid.uuid4(),
                tenant_id=connector.tenant_id,
                project_id=connector.project_id,
                started_by=admin_user.id,
                connector_id=connector.id,
                job_type="connector_sync",
                status="failed",
                error_message="Connector sync failed: unknown -- connect your own AI",
                result_details={"error_code": "ai_not_configured"},
                completed_at=datetime(2026, 11, 8, 9, 0, 0, tzinfo=timezone.utc),
            )
        )
        db_session.commit()

        response = admin_client.get(f"/api/admin/connectors/{connector.id}")

        assert response.status_code == 200, response.text
        row = response.json()
        assert row["last_error_code"] == "ai_not_configured"

    def test_admin_connector_row_last_error_code_null_for_other_failures(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
        admin_user,
    ):
        from backend.models.connectors.ingestion_jobs import IngestionJob

        db_session.add(
            IngestionJob(
                id=uuid.uuid4(),
                tenant_id=connector.tenant_id,
                project_id=connector.project_id,
                started_by=admin_user.id,
                connector_id=connector.id,
                job_type="connector_sync",
                status="failed",
                error_message="HTTP 500 Internal Server Error",
                result_details={"error_kind": "unknown"},
                completed_at=datetime(2026, 11, 8, 9, 0, 0, tzinfo=timezone.utc),
            )
        )
        db_session.commit()

        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["last_error_message"] == "HTTP 500 Internal Server Error"
        assert row["last_error_code"] is None

    def test_admin_connector_row_last_error_message_null_when_no_failed_job(
        self,
        admin_client: TestClient,
        connector: ConnectorConfig,
    ):
        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["last_error_message"] is None

    def test_admin_connector_row_exposes_last_sync_summary_with_reconciliation(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ):
        connector.last_sync_summary = {
            "reconciliation": {"renamed": 3, "moved": 1, "restored": 2},
        }
        db_session.add(connector)
        db_session.commit()

        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["last_sync_summary"] == {
            "reconciliation": {"renamed": 3, "moved": 1, "restored": 2},
        }

    def test_admin_connector_row_last_sync_summary_defaults_to_null(
        self,
        admin_client: TestClient,
        connector: ConnectorConfig,
    ):
        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["last_sync_summary"] is None

    def test_admin_connector_rows_include_media_transcript_and_failure_counts(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ):
        db_session.add_all(
            [
                Document(
                    title="Interview recording",
                    source_path="/drive/interview.mp3",
                    mime_type="audio/mpeg",
                    project_id=connector.project_id,
                    connector_config_id=connector.id,
                    processing_status="not_processed",
                    kind="media",
                ),
                Document(
                    title="Consent image",
                    source_path="/drive/consent.png",
                    mime_type="image/png",
                    project_id=connector.project_id,
                    connector_config_id=connector.id,
                    processing_status="not_processed",
                    kind="media",
                ),
                Document(
                    title="Interview transcript",
                    source_path="/drive/transcript.txt",
                    mime_type="text/plain",
                    project_id=connector.project_id,
                    connector_config_id=connector.id,
                    processing_status="complete",
                    kind="text",
                ),
                Document(
                    title="Corrupt PDF",
                    source_path="/drive/corrupt.pdf",
                    mime_type="application/pdf",
                    project_id=connector.project_id,
                    connector_config_id=connector.id,
                    processing_status="failed",
                    kind="text",
                ),
                Document(
                    title="Queued file",
                    source_path="/drive/queued.pdf",
                    mime_type="application/pdf",
                    project_id=connector.project_id,
                    connector_config_id=connector.id,
                    processing_status="pending",
                    kind="text",
                ),
                Document(
                    title="Different connector",
                    source_path="/drive/other.mp4",
                    mime_type="video/mp4",
                    project_id=connector.project_id,
                    connector_config_id=None,
                    processing_status="not_processed",
                    kind="media",
                ),
            ]
        )
        db_session.commit()

        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["ingestion_status"]["registered_media"] == 2
        assert row["ingestion_status"]["registered_images"] == 1
        assert row["ingestion_status"]["registered_audio"] == 1
        assert row["ingestion_status"]["registered_video"] == 0
        assert row["ingestion_status"]["registered_other_media"] == 0
        assert row["ingestion_status"]["extracted_transcripts"] == 1
        assert row["ingestion_status"]["pending_processing"] == 1
        assert row["ingestion_status"]["failed_processing"] == 1
        # The single Corrupt PDF seeded above has no processing_error
        # (legacy-row case), so it surfaces with a null reason rather
        # than disappearing from recent_failures.
        recent = row["ingestion_status"]["recent_failures"]
        assert len(recent) == 1
        assert recent[0]["title"] == "Corrupt PDF"
        assert recent[0]["processing_error"] is None

    def test_recent_failures_surface_processing_error_and_cap_at_five(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ) -> None:
        from datetime import timedelta

        base_time = datetime(2026, 5, 1, 9, 0, 0, tzinfo=timezone.utc)
        for i in range(7):
            doc = Document(
                title=f"failed-{i}",
                source_path=f"/drive/failed-{i}.pdf",
                mime_type="application/pdf",
                project_id=connector.project_id,
                connector_config_id=connector.id,
                processing_status="failed",
                processing_error=f"reason-{i}",
                kind="text",
            )
            doc.updated_at = base_time + timedelta(minutes=i)
            db_session.add(doc)
        db_session.commit()

        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        recent = row["ingestion_status"]["recent_failures"]
        assert len(recent) == 5
        # Most-recent first; reasons preserved verbatim.
        assert [f["title"] for f in recent] == [
            "failed-6",
            "failed-5",
            "failed-4",
            "failed-3",
            "failed-2",
        ]
        assert recent[0]["processing_error"] == "reason-6"
        assert row["ingestion_status"]["failed_processing"] == 7

    def test_recent_failures_skip_other_connectors(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ) -> None:
        # A failure on a different connector must not bleed into this
        # one's recent_failures bucket.
        db_session.add(
            Document(
                title="orphan failure",
                source_path="/drive/orphan.pdf",
                mime_type="application/pdf",
                project_id=connector.project_id,
                connector_config_id=None,
                processing_status="failed",
                processing_error="orphan reason",
                kind="text",
            )
        )
        db_session.commit()

        response = admin_client.get("/api/admin/connectors")

        assert response.status_code == 200, response.text
        row = next(item for item in response.json() if item["id"] == str(connector.id))
        assert row["ingestion_status"]["recent_failures"] == []
