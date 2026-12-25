"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestPurgeConnectorOntology:
    def test_emits_audit_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ) -> None:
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
        db_session.commit()

        response = admin_client.post(f"/api/connectors/{connector.id}/purge-data")

        assert response.status_code == 200, response.text
        audit = db_session.scalars(
            select(AuditLog)
            .where(AuditLog.event_type == "connector.data.purge")
            .where(AuditLog.target_id == str(connector.id))
        ).one()
        assert audit.target_type == "connector"
        assert audit.details["project_id"] == str(connector.project_id)
        assert audit.details["connector_type"] == connector.connector_type
        assert audit.details["documents_deleted"] == 1
        assert audit.details["chunks_deleted"] == 1
        assert audit.details["tables_deleted"] == 0

    def test_purge_removes_connector_ontology_without_archiving_shared_entities(
        self,
        admin_client: TestClient,
        db_session: Session,
        connector: ConnectorConfig,
    ) -> None:
        doc = Document(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            connector_config_id=connector.id,
            title="Connector doc",
            source_path="/drive/connector.txt",
            chunk_count=1,
        )
        other_doc = Document(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            title="Other doc",
            source_path="/manual/other.txt",
            chunk_count=0,
        )
        table = DataTable(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            connector_config_id=connector.id,
            display_name="connector_table",
            pg_table_name=f"data_{connector.id.hex[:8]}_ontology",
            columns=[{"name": "id", "type": "BIGINT"}],
            row_count=1,
        )
        db_session.add_all([doc, other_doc, table])
        db_session.flush()
        chunk = DocumentChunk(
            tenant_id=connector.tenant_id,
            document_id=doc.id,
            chunk_index=0,
            content="Connector text",
            token_count=2,
        )
        connector_only = Entity(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            entity_type="person",
            canonical_name="Connector Only",
            mention_count=2,
            source_documents=[str(doc.id)],
        )
        shared = Entity(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            entity_type="person",
            canonical_name="Shared",
            mention_count=3,
            source_documents=[str(doc.id), str(other_doc.id)],
        )
        db_session.add_all([chunk, connector_only, shared])
        db_session.flush()
        relationship = EntityRelationship(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            from_entity_id=connector_only.id,
            to_entity_id=shared.id,
            relationship_type="related_to",
            source_chunk_id=chunk.id,
        )
        profile = TabularOntologyProfile(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            datatable_id=table.id,
            schema_fingerprint="schema",
            profile_fingerprint="profile",
            row_count=1,
        )
        db_session.add_all([relationship, profile])
        db_session.flush()
        proposal = TabularOntologyProposal(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            datatable_id=table.id,
            profile_id=profile.id,
            status="approved",
            title="Connector mapping proposal",
            proposal={},
            mapping_config={},
            confidence=1.0,
        )
        db_session.add(proposal)
        db_session.flush()
        mapping = TabularOntologyMapping(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            datatable_id=table.id,
            proposal_id=proposal.id,
            version=1,
            status="active",
            name="Connector mapping",
            schema_fingerprint="schema",
            mapping_config={
                "entity_type": "person",
                "identity_columns": ["id"],
                "property_mappings": [],
                "relationship_mappings": [],
            },
        )
        db_session.add(mapping)
        db_session.flush()
        run = TabularOntologyMaterializationRun(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="schema",
            status="completed",
            row_count=1,
            entity_count=1,
            relationship_count=1,
        )
        db_session.add(run)
        db_session.flush()
        ts_ref = EntityTimeSeriesPropertyRef(
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            entity_id=connector_only.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            datatable_id=table.id,
            property_name="price",
            timestamp_column="ts",
            value_column="value",
            value_type="number",
            identity_filter={"id": 1},
        )
        db_session.add_all(
            [
                EntityDocumentContribution(
                    tenant_id=connector.tenant_id,
                    project_id=connector.project_id,
                    document_id=doc.id,
                    entity_id=connector_only.id,
                    mention_count=2,
                ),
                EntityDocumentContribution(
                    tenant_id=connector.tenant_id,
                    project_id=connector.project_id,
                    document_id=doc.id,
                    entity_id=shared.id,
                    mention_count=1,
                ),
                EntityDocumentContribution(
                    tenant_id=connector.tenant_id,
                    project_id=connector.project_id,
                    document_id=other_doc.id,
                    entity_id=shared.id,
                    mention_count=2,
                ),
                EntityDocumentContribution(
                    tenant_id=connector.tenant_id,
                    project_id=connector.project_id,
                    document_id=doc.id,
                    relationship_id=relationship.id,
                ),
                EntityTabularContribution(
                    tenant_id=connector.tenant_id,
                    project_id=connector.project_id,
                    datatable_id=table.id,
                    mapping_id=mapping.id,
                    materialization_run_id=run.id,
                    entity_id=connector_only.id,
                    row_key="row-1",
                    source_columns={"id": 1},
                    identity_values={"id": 1},
                ),
                EntityTabularContribution(
                    tenant_id=connector.tenant_id,
                    project_id=connector.project_id,
                    datatable_id=table.id,
                    mapping_id=mapping.id,
                    materialization_run_id=run.id,
                    relationship_id=relationship.id,
                    row_key="row-1",
                    relationship_key="rel-1",
                    source_columns={"id": 1},
                    identity_values={"id": 1},
                ),
                ts_ref,
                AssetEdge(
                    tenant_id=connector.tenant_id,
                    upstream_kind=AssetKind.DOCUMENT.value,
                    upstream_id=doc.id,
                    downstream_kind=AssetKind.ENTITY.value,
                    downstream_id=connector_only.id,
                    edge_type="produces",
                ),
                AssetEdge(
                    tenant_id=connector.tenant_id,
                    upstream_kind=AssetKind.DATATABLE.value,
                    upstream_id=table.id,
                    downstream_kind=AssetKind.ENTITY.value,
                    downstream_id=connector_only.id,
                    edge_type="produces",
                ),
                AssetMaterialization(
                    tenant_id=connector.tenant_id,
                    asset_kind="tabular_ontology_mapping",
                    asset_id=mapping.id,
                ),
            ]
        )
        _projection_run, projection_envelope = start_projection_run(
            db_session,
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            source_asset_kind=AssetKind.DATATABLE,
            source_asset_id=table.id,
            trigger_kind="test",
            projector_id="test_projector",
            write_scope=f"test:{table.id}",
        )
        property_provenance = record_entity_property_provenance(
            db_session,
            project_id=connector.project_id,
            entity_id=connector_only.id,
            property_name="canonical_name",
            value=connector_only.canonical_name,
            source_kind=AssetKind.DATATABLE,
            source_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            source_columns=["id"],
            identity_values={"id": 1},
            tenant_id=connector.tenant_id,
            emitter={"kind": "system", "tool_name": "test"},
            projection_envelope=projection_envelope,
        )
        db_session.commit()
        profile_id = profile.id
        proposal_id = proposal.id
        mapping_id = mapping.id
        run_id = run.id
        property_provenance_id = property_provenance.id
        relationship_id = relationship.id
        ts_ref_id = ts_ref.id
        doc_id = doc.id
        table_id = table.id
        connector_only_id = connector_only.id
        shared_id = shared.id
        other_doc_id = other_doc.id

        response = admin_client.post(f"/api/connectors/{connector.id}/purge-data")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ontology_document_contributions_deleted"] == 3
        assert body["ontology_tabular_contributions_deleted"] == 2
        assert body["ontology_profiles_deleted"] == 1
        assert body["ontology_proposals_deleted"] == 1
        assert body["ontology_mappings_deleted"] == 1
        assert body["ontology_materialization_runs_deleted"] == 1
        assert body["ontology_time_series_refs_deleted"] == 1
        assert body["ontology_property_provenance_deleted"] == 1
        assert body["ontology_materializations_deleted"] == 1
        assert body["ontology_lineage_edges_deleted"] == 2
        assert body["ontology_relationships_deleted"] == 1
        assert body["ontology_entities_archived"] == 1

        db_session.expunge_all()
        assert db_session.get(TabularOntologyProfile, profile_id) is None
        assert db_session.get(TabularOntologyProposal, proposal_id) is None
        assert db_session.get(TabularOntologyMapping, mapping_id) is None
        assert db_session.get(TabularOntologyMaterializationRun, run_id) is None
        assert db_session.get(OntologyPropertyProvenance, property_provenance_id) is None
        assert db_session.get(EntityRelationship, relationship_id) is None
        assert db_session.get(EntityTimeSeriesPropertyRef, ts_ref_id) is None
        assert db_session.get(Document, doc_id) is None
        assert db_session.get(DataTable, table_id) is None
        archived_entity = db_session.get(Entity, connector_only_id)
        assert archived_entity is not None
        assert archived_entity.archived_at is not None
        retained_entity = db_session.get(Entity, shared_id)
        assert retained_entity is not None
        assert retained_entity.archived_at is None
        assert retained_entity.source_documents == [str(other_doc_id)]
        assert retained_entity.mention_count == 2
        remaining_contributions = db_session.scalars(
            select(EntityDocumentContribution).where(
                EntityDocumentContribution.entity_id == shared_id
            )
        ).all()
        assert len(remaining_contributions) == 1
