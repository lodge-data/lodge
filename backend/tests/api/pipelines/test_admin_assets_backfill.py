"""Tests for the admin asset-registry endpoints."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.core.ingestion.source_blobs import source_blob_key
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.tests.api.apps.admin_assets_helpers import *  # noqa: F403


class TestBackfill:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.post(
            "/api/admin/assets/document.chunks/backfill",
            json={"dry_run": True},
        )
        assert res.status_code == 403

    def test_dynamic_dry_run_scopes_to_project_and_audits(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        document = Document(
            title="Backfill me",
            source_path="backfill.txt",
            project_id=project.id,
            processing_status="completed",
        )
        db_session.add(document)
        db_session.flush()
        add_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(document.id))
        db_session.commit()

        res = admin_client.post(
            "/api/admin/assets/document.chunks/backfill",
            json={
                "dry_run": True,
                "project_id": str(project.id),
                "limit": 10,
            },
        )
        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["asset_key"] == "document.chunks"
        assert body["dry_run"] is True
        assert body["partition_kind"] == "dynamic"
        assert body["project_id"] == str(project.id)
        assert body["planned"] == [{"key": "document.chunks", "partition_key": str(document.id)}]
        assert body["per_partition"] == []

        audits = list(
            db_session.execute(
                select(AuditLog)
                .where(col(AuditLog.event_type) == "admin.asset.backfill")
                .where(col(AuditLog.target_id) == "document.chunks")
            )
            .scalars()
            .all()
        )
        assert audits
        assert audits[-1].details["dry_run"] is True
        assert audits[-1].details["planned_count"] == 1

    def test_pending_embedding_dry_run_scopes_to_project(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        document = Document(
            title="Pending upload",
            source_path="pending-upload.pdf",
            project_id=project.id,
            processing_status="pending_embedding",
            processing_error="Embedding provider not configured",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add(document)
        db_session.commit()
        db_session.refresh(document)

        res = admin_client.post(
            "/api/admin/assets/documents/pending-embedding/backfill",
            json={
                "dry_run": True,
                "project_id": str(project.id),
                "limit": 10,
            },
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["dry_run"] is True
        assert body["project_id"] == str(project.id)
        assert body["total"] == 1
        assert body["planned"] == [
            {
                "document_id": str(document.id),
                "project_id": str(project.id),
                "title": "Pending upload",
                "source_path": "pending-upload.pdf",
                "processing_status": "pending_embedding",
                "processing_error": "Embedding provider not configured",
            }
        ]

    def test_pending_embedding_dry_run_scopes_to_tenant(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        tenant_scoped = Document(
            tenant_id=uuid.uuid4(),
            title="Foreign tenant pending upload",
            source_path="foreign-tenant.pdf",
            project_id=project.id,
            processing_status="pending_embedding",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        active_tenant = Document(
            title="Active tenant pending upload",
            source_path="active-tenant.pdf",
            project_id=project.id,
            processing_status="pending_embedding",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add_all([tenant_scoped, active_tenant])
        db_session.commit()
        db_session.refresh(active_tenant)

        res = admin_client.post(
            "/api/admin/assets/documents/pending-embedding/backfill",
            json={"dry_run": True, "limit": 10},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 1
        assert body["planned"][0]["document_id"] == str(active_tenant.id)

    def test_pending_embedding_run_queues_document_vectors_execution(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        document = Document(
            title="Pending upload",
            source_path="pending-upload.pdf",
            project_id=project.id,
            processing_status="pending_embedding",
            original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
        )
        db_session.add(document)
        db_session.commit()
        db_session.refresh(document)

        res = admin_client.post(
            "/api/admin/assets/documents/pending-embedding/backfill",
            json={
                "dry_run": False,
                "project_id": str(project.id),
                "limit": 10,
            },
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["dry_run"] is False
        assert body["total"] == 1
        assert body["succeeded"] == 1
        result = body["results"][0]
        assert result["document_id"] == str(document.id)
        assert result["status"] == "queued"
        execution = db_session.get(AssetGraphExecution, uuid.UUID(result["execution_id"]))
        assert execution is not None
        assert execution.asset_key == "document.vectors"
        assert execution.partition_key == str(document.id)
        assert execution.source == "pending_embedding_backfill"
        assert execution.status == AssetGraphExecutionStatus.QUEUED
        assert has_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(document.id))

    def test_run_queues_no_chunks_documents_that_still_have_their_original(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """A document wrongly marked as having nothing to index, while its
        original is still stored, is queued again; a document with no original
        and one skipped for another reason are left alone."""
        stranded_id = uuid.uuid4()
        stranded = Document(
            id=stranded_id,
            title="Lost its chunks",
            source_path="lost-chunks.pdf",
            project_id=project.id,
            processing_status="skipped_permanent",
            processing_error="no_chunks",
            original_blob_key=source_blob_key(project_id=project.id, document_id=stranded_id),
        )
        no_original = Document(
            title="Nothing to chunk",
            source_path="nothing.pdf",
            project_id=project.id,
            processing_status="skipped_permanent",
            processing_error="no_chunks",
        )
        other_reason_id = uuid.uuid4()
        other_reason = Document(
            id=other_reason_id,
            title="Rejected content",
            source_path="rejected.pdf",
            project_id=project.id,
            processing_status="skipped_permanent",
            processing_error="unsupported_format",
            original_blob_key=source_blob_key(project_id=project.id, document_id=other_reason_id),
        )
        db_session.add_all([stranded, no_original, other_reason])
        db_session.commit()
        db_session.refresh(stranded)

        res = admin_client.post(
            "/api/admin/assets/documents/pending-embedding/backfill",
            json={"dry_run": False, "project_id": str(project.id), "limit": 10},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert [row["document_id"] for row in body["planned"]] == [str(stranded.id)]
        assert body["planned"][0]["processing_status"] == "skipped_permanent"
        result = body["results"][0]
        assert result["status"] == "queued"
        execution = db_session.get(AssetGraphExecution, uuid.UUID(result["execution_id"]))
        assert execution is not None
        assert execution.asset_key == "document.vectors"
        assert execution.partition_key == str(stranded.id)

    def test_cancel_queued_asset_execution(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        execution = AssetGraphExecution(
            asset_key="document.chunks",
            partition_key=str(uuid.uuid4()),
            dedupe_key=f"legacy\x1fdocument.chunks\x1f{uuid.uuid4()}",
            source="pending_embedding_backfill",
        )
        db_session.add(execution)
        db_session.commit()
        db_session.refresh(execution)

        res = admin_client.post(f"/api/admin/assets/executions/{execution.id}/cancel")

        assert res.status_code == 200, res.text
        db_session.refresh(execution)
        assert execution.status == AssetGraphExecutionStatus.CANCELLED
        assert execution.last_finished_at is not None

    def test_explicit_dynamic_key_must_match_project_scope(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        other_project = Project(
            id=uuid.uuid4(),
            name="Other Project",
            description="outside requested scope",
            owner_id=admin_user.id,
        )
        db_session.add(other_project)
        db_session.flush()
        outside_doc = Document(
            title="Wrong project",
            source_path="outside.txt",
            project_id=other_project.id,
        )
        db_session.add(outside_doc)
        db_session.flush()
        add_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(outside_doc.id))
        db_session.commit()

        res = admin_client.post(
            "/api/admin/assets/document.chunks/backfill",
            json={
                "dry_run": True,
                "project_id": str(project.id),
                "partition_keys": [str(outside_doc.id)],
            },
        )
        assert res.status_code == 403
        assert res.json()["detail"] == "partition key is outside the requested project scope"

    def test_explicit_key_for_a_live_document_never_registered_is_backfilled(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        document = Document(
            title="Written before keys registered on first use",
            source_path="legacy.txt",
            project_id=project.id,
        )
        db_session.add(document)
        db_session.commit()

        res = admin_client.post(
            "/api/admin/assets/entities/backfill",
            json={"dry_run": False, "partition_keys": [str(document.id)]},
        )

        assert res.status_code == 200, res.json()
        assert res.json()["planned"] == [{"key": "entities", "partition_key": str(document.id)}]
        db_session.expire_all()
        assert has_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(document.id))

    def test_explicit_key_for_a_deleted_document_never_registered_is_refused(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        document = Document(
            title="Deleted",
            source_path="deleted.txt",
            project_id=project.id,
            deleted_at=datetime.now(timezone.utc),
        )
        db_session.add(document)
        db_session.commit()

        res = admin_client.post(
            "/api/admin/assets/document.chunks/backfill",
            json={"dry_run": True, "partition_keys": [str(document.id)]},
        )

        assert res.status_code == 400
        assert str(document.id) in res.json()["detail"]
        db_session.expire_all()
        assert not has_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(document.id))

    def test_unregistered_key_outside_the_project_scope_is_refused_unregistered(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        other_project = Project(
            id=uuid.uuid4(),
            name="Other Project",
            description="outside requested scope",
            owner_id=admin_user.id,
        )
        db_session.add(other_project)
        db_session.flush()
        outside_doc = Document(
            title="Wrong project", source_path="outside.txt", project_id=other_project.id
        )
        db_session.add(outside_doc)
        db_session.commit()

        res = admin_client.post(
            "/api/admin/assets/document.chunks/backfill",
            json={
                "dry_run": False,
                "project_id": str(project.id),
                "partition_keys": [str(outside_doc.id)],
            },
        )

        assert res.status_code == 403
        db_session.expire_all()
        assert not has_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(outside_doc.id))

    def test_document_entities_backfill_queues_without_inline_projection(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        document = Document(
            title="Queue ontology extraction",
            source_path="queued-ontology.txt",
            project_id=project.id,
            processing_status="completed",
        )
        db_session.add(document)
        db_session.flush()
        add_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(document.id))
        db_session.commit()

        res = admin_client.post(
            "/api/admin/assets/entities/backfill",
            json={
                "dry_run": False,
                "project_id": str(project.id),
                "partition_keys": [str(document.id)],
            },
        )

        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["asset_key"] == "entities"
        assert body["dry_run"] is False
        assert body["partition_kind"] == "dynamic"
        assert body["planned"] == [{"key": "entities", "partition_key": str(document.id)}]
        assert body["total"] == 1
        assert body["succeeded"] == 0
        assert body["failed"] == 0
        assert body["per_partition"] == [
            {
                "key": "entities",
                "partition_key": str(document.id),
                "status": "queued",
                "duration_ms": 0,
                "error": None,
            }
        ]

        execution = db_session.execute(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.asset_key) == "entities")
            .where(col(AssetGraphExecution.partition_key) == str(document.id))
        ).scalar_one()
        assert execution.status == AssetGraphExecutionStatus.QUEUED
        assert execution.source == "manual_ontology_dashboard"

        projection_runs = db_session.execute(select(OntologyProjectionRun)).scalars().all()
        assert projection_runs == []

        audits = list(
            db_session.execute(
                select(AuditLog)
                .where(col(AuditLog.event_type) == "admin.asset.backfill")
                .where(col(AuditLog.target_id) == "entities")
            )
            .scalars()
            .all()
        )
        assert audits
        assert audits[-1].details["dry_run"] is False
        assert audits[-1].details["planned_count"] == 1
        assert audits[-1].details["executed_count"] == 1
        assert audits[-1].details["queued"] == 1


# ---------------------------------------------------------------------
# /admin/assets/{key}/materialize
# ---------------------------------------------------------------------
