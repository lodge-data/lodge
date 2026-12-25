"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestPurgeConnectorActions:
    def test_purge_cascades_through_network_mappings(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ) -> None:
        """OpenAlex (and any future connector that builds networks from
        synced DataTables) leaves NetworkMapping + NetworkWorkspace rows
        referencing those tables. Both FKs were declared without ON
        DELETE CASCADE, so purging without clearing dependents first
        raised ForeignKeyViolation in production. Regression: a purge
        with the full chain present must succeed and leave the
        dependents removed."""
        nodes = DataTable(
            project_id=connector.project_id,
            connector_config_id=connector.id,
            display_name="authors",
            pg_table_name=f"data_{connector.id.hex[:8]}_authors",
            row_count=2,
        )
        edges = DataTable(
            project_id=connector.project_id,
            connector_config_id=connector.id,
            display_name="coauthorship_edges",
            pg_table_name=f"data_{connector.id.hex[:8]}_edges",
            row_count=1,
        )
        db_session.add_all([nodes, edges])
        db_session.flush()
        mapping = NetworkMapping(
            project_id=connector.project_id,
            display_name="coauthorship",
            node_table_id=nodes.id,
            edge_table_id=edges.id,
            node_id_col="id",
            node_label_col="name",
            edge_source_col="source",
            edge_target_col="target",
        )
        db_session.add(mapping)
        db_session.flush()
        workspace = NetworkWorkspace(
            project_id=connector.project_id,
            name="coauthorship-net",
            source_type="mapping",
            mapping_id=mapping.id,
        )
        db_session.add(workspace)
        db_session.commit()

        ws_id = workspace.id
        map_id = mapping.id
        nodes_id = nodes.id
        edges_id = edges.id

        response = admin_client.post(f"/api/connectors/{connector.id}/purge-data")
        assert response.status_code == 200, response.text

        # Purge runs in a separate session — drop the test session's
        # identity map so re-queries hit fresh SQL instead of returning
        # stale ORM-cached rows that no longer exist in the DB.
        db_session.expunge_all()

        ws_q = select(NetworkWorkspace).where(NetworkWorkspace.id == ws_id)
        assert db_session.scalars(ws_q).first() is None
        map_q = select(NetworkMapping).where(NetworkMapping.id == map_id)
        assert db_session.scalars(map_q).first() is None
        assert db_session.scalars(select(DataTable).where(DataTable.id == nodes_id)).first() is None
        assert db_session.scalars(select(DataTable).where(DataTable.id == edges_id)).first() is None

    def test_dry_run_counts_without_deleting_or_syncing(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.workers.ingest as ingest

        monkeypatch.setattr(
            ingest.process_connector_sync,
            "send",
            lambda **_kwargs: pytest.fail("a purge never starts a sync"),
        )
        doc = Document(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            connector_config_id=connector.id,
            title="Synced transcript",
            source_path="/drive/transcript.txt",
            chunk_count=1,
        )
        db_session.add(doc)
        db_session.flush()
        db_session.add(
            DocumentChunk(
                tenant_id=connector.tenant_id,
                document_id=doc.id,
                chunk_index=0,
                content="Interview text",
                token_count=2,
            )
        )
        db_session.add(
            ConnectorStreamState(
                connector_id=connector.id,
                stream_name="files",
                state_json={"cursor": "abc"},
                tenant_id=connector.tenant_id,
            )
        )
        db_session.commit()

        response = admin_client.post(
            f"/api/connectors/{connector.id}/purge-data",
            json={"dry_run": True},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["dry_run"] is True
        assert "rebuild_requested" not in body
        assert "job_id" not in body
        assert body["documents_to_delete"] == 1
        assert body["chunks_to_delete"] == 1
        assert body["stream_states_to_delete"] == 1
        assert body["documents_deleted"] == 0
        assert body["chunks_deleted"] == 0
        assert body["stream_states_deleted"] == 0
        assert db_session.get(Document, doc.id) is not None
        assert db_session.get(ConnectorStreamState, (connector.id, "files")) is not None

        audit = db_session.scalars(
            select(AuditLog)
            .where(AuditLog.event_type == "connector.data.purge_dry_run")
            .where(AuditLog.target_id == str(connector.id))
        ).one()
        assert audit.details["dry_run"] is True
        assert "rebuild_requested" not in audit.details
        assert audit.details["documents_deleted"] == 0
        assert audit.details["documents_to_delete"] == 1

    def test_purge_refuses_the_retired_rebuild_option(
        self,
        admin_client: TestClient,
        connector: ConnectorConfig,
    ) -> None:
        response = admin_client.post(
            f"/api/connectors/{connector.id}/purge-data",
            json={"rebuild": True},
        )

        assert response.status_code == 422, response.text

    def test_purge_clears_stream_state_and_audits_without_syncing(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.workers.ingest as ingest
        from backend.models.connectors.ingestion_jobs import IngestionJob

        monkeypatch.setattr(
            ingest.process_connector_sync,
            "send",
            lambda **_kwargs: pytest.fail("a purge never starts a sync"),
        )
        doc = Document(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            connector_config_id=connector.id,
            title="Synced transcript",
            source_path="/drive/transcript.txt",
            chunk_count=1,
        )
        db_session.add(doc)
        db_session.flush()
        chunk = DocumentChunk(
            tenant_id=connector.tenant_id,
            document_id=doc.id,
            chunk_index=0,
            content="Interview text",
            token_count=2,
        )
        db_session.add(chunk)
        db_session.add(
            ConnectorStreamState(
                connector_id=connector.id,
                stream_name="files",
                state_json={"cursor": "abc"},
                tenant_id=connector.tenant_id,
            )
        )
        db_session.commit()
        doc_id = doc.id
        chunk_id = chunk.id
        connector_id = connector.id

        response = admin_client.post(f"/api/connectors/{connector_id}/purge-data", json={})

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["dry_run"] is False
        assert body["documents_deleted"] == 1
        assert body["chunks_deleted"] == 1
        assert body["stream_states_deleted"] == 1
        assert db_session.exec(select(IngestionJob)).all() == []

        db_session.expunge_all()
        assert db_session.get(Document, doc_id) is None
        assert db_session.get(DocumentChunk, chunk_id) is None
        assert db_session.get(ConnectorStreamState, (connector_id, "files")) is None
        audit = db_session.scalars(
            select(AuditLog)
            .where(AuditLog.event_type == "connector.data.purge")
            .where(AuditLog.target_id == str(connector_id))
        ).one()
        assert audit.details["stream_states_deleted"] == 1
