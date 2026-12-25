"""Tests for backfill_pipeline_audit."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.pipelines.pipeline_run_outputs import PipelineRunOutput
from backend.models.pipelines.pipeline_runs import PipelineAuditEntry, PipelineRun
from backend.models.projects.projects import Project
from backend.scripts.backfills.backfill_pipeline_audit import backfill_pipeline_audit

pytestmark = pytest.mark.unit


def _run(
    session: Session,
    project: Project,
    pipeline_type: str,
) -> PipelineRun:
    r = PipelineRun(
        id=uuid.uuid4(),
        project_id=project.id,
        pipeline_type=pipeline_type,
        status="succeeded",
    )
    session.add(r)
    session.flush()
    return r


def _audit(
    session: Session,
    run: PipelineRun,
    *,
    item_id: str,
    action: str,
    details: dict | None = None,
) -> PipelineAuditEntry:
    entry = PipelineAuditEntry(
        run_id=run.id,
        item_id=item_id,
        action=action,
        details=details or {},
    )
    session.add(entry)
    session.flush()
    return entry


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Audit target",
    )
    session.add(entity)
    session.flush()
    return entity


def _document(session: Session, project: Project) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Audit source",
        source_path=f"/tmp/{uuid.uuid4()}.txt",
        mime_type="text/plain",
    )
    session.add(document)
    session.flush()
    return document


class TestEntityExtraction:
    def test_create_emits_doc_to_entity_edge(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "entity_extraction")
        entity_id = _entity(db_session, project).id
        doc_id = _document(db_session, project).id
        _audit(
            db_session,
            run,
            item_id=str(entity_id),
            action="create",
            details={"document_id": str(doc_id)},
        )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()

        assert counts["entity_edges"] == 1
        assert counts["entity_run_outputs"] == 1
        edge = db_session.scalars(
            select(AssetEdge)
            .where(AssetEdge.upstream_id == doc_id)
            .where(AssetEdge.downstream_id == entity_id)
        ).one()
        assert edge.edge_type == "produces"
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["action"] == "create"

        output = db_session.scalars(
            select(PipelineRunOutput)
            .where(PipelineRunOutput.pipeline_run_id == run.id)
            .where(PipelineRunOutput.asset_id == entity_id)
        ).one()
        assert output.asset_kind == "entity"

    def test_merge_action_also_emits(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "entity_extraction")
        entity_id = _entity(db_session, project).id
        doc_id = _document(db_session, project).id
        _audit(
            db_session,
            run,
            item_id=str(entity_id),
            action="merge",
            details={"document_id": str(doc_id)},
        )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        assert counts["entity_edges"] == 1

    def test_missing_document_id_skips_edge_but_records_output(
        self, db_session: Session, project: Project
    ) -> None:
        run = _run(db_session, project, "entity_extraction")
        entity_id = _entity(db_session, project).id
        _audit(
            db_session,
            run,
            item_id=str(entity_id),
            action="create",
            details={},  # no document_id
        )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        # No edge, but the run→entity link still lands.
        assert counts["entity_edges"] == 0
        assert counts["entity_run_outputs"] == 1

    def test_malformed_item_id_is_skipped(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "entity_extraction")
        _audit(
            db_session,
            run,
            item_id="not-a-uuid",
            action="create",
            details={"document_id": str(uuid.uuid4())},
        )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        assert counts["skipped"] == 1
        assert counts["entity_edges"] == 0

    def test_speculative_actions_are_ignored(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "entity_extraction")
        # These must NOT be backfilled into edges — the plan calls
        # them speculative.
        for action in ("skipped", "failed", "relationship", "dedup_merge"):
            _audit(
                db_session,
                run,
                item_id=str(uuid.uuid4()),
                action=action,
                details={"document_id": str(uuid.uuid4())},
            )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        assert counts["entity_edges"] == 0
        assert counts["entity_run_outputs"] == 0


class TestDriveSync:
    def test_processed_emits_document_output(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "drive_sync")
        doc_id = _document(db_session, project).id
        _audit(
            db_session,
            run,
            item_id="Untitled",
            action="processed",
            details={"document_id": str(doc_id)},
        )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        assert counts["document_run_outputs"] == 1

        output = db_session.scalars(
            select(PipelineRunOutput)
            .where(PipelineRunOutput.pipeline_run_id == run.id)
            .where(PipelineRunOutput.asset_id == doc_id)
        ).one()
        assert output.asset_kind == "document"

    def test_skipped_and_failed_are_ignored(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "drive_sync")
        for action in ("skipped", "failed"):
            _audit(
                db_session,
                run,
                item_id="x",
                action=action,
                details={"document_id": str(uuid.uuid4())},
            )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        assert counts["document_run_outputs"] == 0


class TestIdempotency:
    def test_rerun_produces_no_duplicates(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "entity_extraction")
        entity_id = _entity(db_session, project).id
        doc_id = _document(db_session, project).id
        _audit(
            db_session,
            run,
            item_id=str(entity_id),
            action="create",
            details={"document_id": str(doc_id)},
        )

        backfill_pipeline_audit(db_session)
        db_session.commit()
        backfill_pipeline_audit(db_session)
        db_session.commit()

        edges = list(
            db_session.scalars(select(AssetEdge).where(AssetEdge.downstream_id == entity_id)).all()
        )
        outputs = list(
            db_session.scalars(
                select(PipelineRunOutput).where(PipelineRunOutput.asset_id == entity_id)
            ).all()
        )
        assert len(edges) == 1
        assert len(outputs) == 1


class TestTenantPropagation:
    def test_emitted_rows_carry_run_tenant(self, db_session: Session, project: Project) -> None:
        tenant_a = project.tenant_id
        run = PipelineRun(
            id=uuid.uuid4(),
            project_id=project.id,
            pipeline_type="entity_extraction",
            status="succeeded",
            tenant_id=tenant_a,
        )
        db_session.add(run)
        db_session.flush()
        entity_id = _entity(db_session, project).id
        doc_id = _document(db_session, project).id
        _audit(
            db_session,
            run,
            item_id=str(entity_id),
            action="create",
            details={"document_id": str(doc_id)},
        )

        backfill_pipeline_audit(db_session)
        db_session.commit()

        edge = db_session.scalars(
            select(AssetEdge).where(AssetEdge.downstream_id == entity_id)
        ).one()
        output = db_session.scalars(
            select(PipelineRunOutput).where(PipelineRunOutput.asset_id == entity_id)
        ).one()
        assert edge.tenant_id == tenant_a
        assert output.tenant_id == tenant_a


class TestNilUuidHandling:
    def test_nil_document_id_skips_edge(self, db_session: Session, project: Project) -> None:
        """Producers sometimes write the all-zeros UUID as a 'no id'
        sentinel; treat it as absent so we don't emit edges to a
        fictional asset."""
        run = _run(db_session, project, "entity_extraction")
        entity_id = _entity(db_session, project).id
        nil = "00000000-0000-0000-0000-000000000000"
        _audit(
            db_session,
            run,
            item_id=str(entity_id),
            action="create",
            details={"document_id": nil},
        )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        # Run output still lands (the entity is real) but no edge.
        assert counts["entity_edges"] == 0
        assert counts["entity_run_outputs"] == 1

    def test_nil_item_id_skips_entirely(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project, "entity_extraction")
        nil = "00000000-0000-0000-0000-000000000000"
        _audit(
            db_session,
            run,
            item_id=nil,
            action="create",
            details={"document_id": str(uuid.uuid4())},
        )

        counts = backfill_pipeline_audit(db_session)
        db_session.commit()
        assert counts["skipped"] == 1
        assert counts["entity_edges"] == 0
        assert counts["entity_run_outputs"] == 0
