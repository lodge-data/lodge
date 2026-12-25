"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from datetime import UTC

from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestConnectorPreviewEndpoint:
    def test_preview_endpoint_uses_content_hash_ancestry_dedup(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
        session_factory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.workers.ingest as ingest_worker
        from backend.core.connectors.security.crypto import encrypt_credentials
        from backend.core.connectors.sources import SourceRegistry
        from backend.workers.ingest import compute_connector_preview

        connector.credentials_encrypted = encrypt_credentials({})
        connector.config_json = {"ingest": {"documents": "extract"}}
        db_session.add(
            Document(
                project_id=connector.project_id,
                connector_config_id=connector.id,
                title="report.pdf",
                source_path="old-provider-id",
                content_hash="stored-sha256",
                processing_status="complete",
                updated_at=datetime(2026, 4, 1, tzinfo=UTC),
                extra_metadata={
                    "md5": "provider-md5",
                    "provider_ancestry": [{"id": "folder-1", "name": "Studies"}],
                },
            )
        )
        db_session.add(connector)
        db_session.commit()

        monkeypatch.setattr(
            SourceRegistry, "get", lambda _connector_type: _PreviewEndpointFakeSource
        )
        monkeypatch.setattr(ingest_worker, "_get_session", session_factory)
        sent_previews: list[tuple[str, str]] = []
        monkeypatch.setattr(
            compute_connector_preview,
            "send",
            lambda *, preview_id, connector_id, project_branch_id: sent_previews.append(
                (preview_id, connector_id)
            ),
        )

        create_response = admin_client.post(f"/api/connectors/{connector.id}/preview-sync")

        assert create_response.status_code == 202, create_response.text
        preview_id = create_response.json()["preview_id"]
        assert sent_previews == [(preview_id, str(connector.id))]
        compute_connector_preview.fn(*sent_previews[0])
        preview_response = admin_client.get(
            f"/api/connectors/{connector.id}/preview-sync/{preview_id}"
        )
        assert preview_response.status_code == 200, preview_response.text
        body = preview_response.json()
        assert body["status"] == "complete", body
        assert body["result"]["totals"]["files_to_process"] == 0
        assert body["result"]["totals"]["files_to_skip"] == 1
        assert body["result"]["by_category"]["documents"]["unchanged"] == 1

    def test_courtlistener_preview_sync_endpoint_returns_sample_records(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        session_factory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.workers.ingest as ingest_worker
        from backend.core.connectors.security.crypto import encrypt_credentials
        from backend.core.connectors.sources.courtlistener_recap import CourtListenerRECAPSource
        from backend.workers.ingest import compute_connector_preview

        connector = ConnectorConfig(
            id=uuid.uuid4(),
            project_id=project.id,
            connector_type="courtlistener_recap",
            display_name="RECAP",
            credentials_encrypted=encrypt_credentials({"api_token": "test-token"}),
            status="active",
            config_json={
                "resource": "recap_documents",
                "docket_id": 69510553,
                "max_records_per_sync": 5,
            },
        )
        db_session.add(connector)
        db_session.commit()

        def fake_fetch(
            self: CourtListenerRECAPSource,
            url: str,
            params: dict[str, Any] | None,
        ) -> dict[str, Any]:
            assert url == "https://www.courtlistener.com/api/rest/v4/recap-documents/"
            assert params == {"docket_entry__docket": 69510553, "page_size": 5}
            return {
                "next": None,
                "results": [
                    {
                        "id": 2974081,
                        "description": "Complaint",
                        "document_number": "1",
                        "date_modified": "2026-05-20T12:00:00Z",
                    }
                ],
            }

        monkeypatch.setattr(CourtListenerRECAPSource, "fetch_page_sync", fake_fetch)
        monkeypatch.setattr(ingest_worker, "_get_session", session_factory)
        sent_previews: list[tuple[str, str]] = []
        monkeypatch.setattr(
            compute_connector_preview,
            "send",
            lambda *, preview_id, connector_id, project_branch_id: sent_previews.append(
                (preview_id, connector_id)
            ),
        )

        create_response = admin_client.post(f"/api/connectors/{connector.id}/preview-sync")

        assert create_response.status_code == 202, create_response.text
        preview_id = create_response.json()["preview_id"]
        assert sent_previews == [(preview_id, str(connector.id))]
        compute_connector_preview.fn(*sent_previews[0])
        preview_response = admin_client.get(
            f"/api/connectors/{connector.id}/preview-sync/{preview_id}"
        )

        assert preview_response.status_code == 200, preview_response.text
        body = preview_response.json()
        assert body["status"] == "complete", body
        assert body["result"]["status"] == "record_preview"
        assert body["result"]["records"] == [
            {
                "id": "recap_documents:2974081",
                "title": "Document 1: Complaint",
                "subtitle": "2026-05-20T12:00:00Z",
                "stream_name": "courtlistener_recap",
            }
        ]
