"""Tests for the live-path entity lineage emission hook.

Ensures ``_emit_entity_lineage`` produces the same shape that
``backfill_pipeline_audit`` emits, so the two paths converge
without duplicating rows or diverging on edge_metadata.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.ontology.resolution.tools import (
    _coerce_document_uuid,
    _emit_entity_lineage,
)
from backend.models.assets.edges import AssetEdge
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.pipelines.pipeline_run_outputs import PipelineRunOutput
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _run(session: Session, project: Project, *, tenant_id: uuid.UUID | None = None) -> PipelineRun:
    r = PipelineRun(
        id=uuid.uuid4(),
        project_id=project.id,
        pipeline_type="entity_extraction",
        status="running",
        tenant_id=tenant_id or project.tenant_id,
    )
    session.add(r)
    session.flush()
    return r


def _entity(session: Session, project: Project) -> Entity:
    e = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name="TestCorp",
        entity_type="organization",
    )
    session.add(e)
    session.flush()
    return e


def _document(session: Session, project: Project) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Source document",
        source_path=f"test:{uuid.uuid4()}",
        mime_type="text/plain",
    )
    session.add(document)
    session.flush()
    return document


class TestCoerceDocumentUuid:
    def test_none_returns_none(self) -> None:
        assert _coerce_document_uuid(None) is None

    def test_empty_string_returns_none(self) -> None:
        assert _coerce_document_uuid("") is None

    def test_malformed_returns_none(self) -> None:
        assert _coerce_document_uuid("not-a-uuid") is None

    def test_nil_uuid_returns_none(self) -> None:
        """Some resolver outputs use the all-zeros UUID as a 'no id'
        sentinel; must not round-trip through the live path so we
        don't emit edges to a fictional asset."""
        assert _coerce_document_uuid("00000000-0000-0000-0000-000000000000") is None

    def test_valid_uuid_round_trips(self) -> None:
        u = uuid.uuid4()
        assert _coerce_document_uuid(str(u)) == u


class TestEmitEntityLineage:
    def test_create_emits_edge_and_run_output(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project)
        entity = _entity(db_session, project)
        doc_id = _document(db_session, project).id
        source_locator = {
            "chunk_id": str(uuid.uuid4()),
            "chunk_index": 2,
            "start_offset": 10,
            "end_offset": 28,
        }

        _emit_entity_lineage(
            db_session,
            run_id=run.id,
            entity_id=entity.id,
            document_id=str(doc_id),
            source_locator=source_locator,
            action="create",
        )
        db_session.commit()

        edge = db_session.scalars(
            select(AssetEdge)
            .where(AssetEdge.upstream_id == doc_id)
            .where(AssetEdge.downstream_id == entity.id)
        ).one()
        assert edge.edge_type == "produces"
        assert edge.locator == source_locator
        assert edge.downstream_locator == {"properties": ["canonical_name"]}
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["action"] == "create"
        assert edge.edge_metadata["source_locator"] == source_locator

        output = db_session.scalars(
            select(PipelineRunOutput)
            .where(PipelineRunOutput.pipeline_run_id == run.id)
            .where(PipelineRunOutput.asset_id == entity.id)
        ).one()
        assert output.asset_kind == "entity"

    def test_merge_action_also_emits(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project)
        entity = _entity(db_session, project)
        doc_id = _document(db_session, project).id

        _emit_entity_lineage(
            db_session,
            run_id=run.id,
            entity_id=entity.id,
            document_id=str(doc_id),
            action="merge",
        )
        db_session.commit()

        edge = db_session.scalars(
            select(AssetEdge).where(AssetEdge.downstream_id == entity.id)
        ).one()
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["action"] == "merge"

    def test_missing_document_id_skips_edge_but_records_output(
        self, db_session: Session, project: Project
    ) -> None:
        run = _run(db_session, project)
        entity = _entity(db_session, project)

        _emit_entity_lineage(
            db_session,
            run_id=run.id,
            entity_id=entity.id,
            document_id="",
            action="create",
        )
        db_session.commit()

        assert (
            db_session.scalars(
                select(AssetEdge).where(AssetEdge.downstream_id == entity.id)
            ).first()
            is None
        )
        output = db_session.scalars(
            select(PipelineRunOutput).where(PipelineRunOutput.asset_id == entity.id)
        ).one()
        assert output is not None

    def test_nil_document_id_skips_edge(self, db_session: Session, project: Project) -> None:
        run = _run(db_session, project)
        entity = _entity(db_session, project)

        _emit_entity_lineage(
            db_session,
            run_id=run.id,
            entity_id=entity.id,
            document_id="00000000-0000-0000-0000-000000000000",
            action="create",
        )
        db_session.commit()

        assert (
            db_session.scalars(
                select(AssetEdge).where(AssetEdge.downstream_id == entity.id)
            ).first()
            is None
        )

    def test_idempotent_when_called_twice(self, db_session: Session, project: Project) -> None:
        """The two paths (live + backfill) may both emit for the same
        (run, entity, doc) tuple. Re-emission must be a no-op via the
        shared dedup keys — otherwise backfill over a live-emitting
        database would double the row count."""
        run = _run(db_session, project)
        entity = _entity(db_session, project)
        doc_id = _document(db_session, project).id

        _emit_entity_lineage(
            db_session,
            run_id=run.id,
            entity_id=entity.id,
            document_id=str(doc_id),
            action="create",
        )
        db_session.commit()
        _emit_entity_lineage(
            db_session,
            run_id=run.id,
            entity_id=entity.id,
            document_id=str(doc_id),
            action="create",
        )
        db_session.commit()

        edges = list(
            db_session.scalars(select(AssetEdge).where(AssetEdge.downstream_id == entity.id)).all()
        )
        outputs = list(
            db_session.scalars(
                select(PipelineRunOutput).where(PipelineRunOutput.asset_id == entity.id)
            ).all()
        )
        assert len(edges) == 1
        assert len(outputs) == 1

    def test_tenant_id_flows_from_run(self, db_session: Session, project: Project) -> None:
        tenant = project.tenant_id
        run = _run(db_session, project, tenant_id=tenant)
        entity = _entity(db_session, project)
        doc_id = _document(db_session, project).id

        _emit_entity_lineage(
            db_session,
            run_id=run.id,
            entity_id=entity.id,
            document_id=str(doc_id),
            action="create",
        )
        db_session.commit()

        edge = db_session.scalars(
            select(AssetEdge).where(AssetEdge.downstream_id == entity.id)
        ).one()
        output = db_session.scalars(
            select(PipelineRunOutput).where(PipelineRunOutput.asset_id == entity.id)
        ).one()
        assert edge.tenant_id == tenant
        assert output.tenant_id == tenant

    def test_missing_run_rejects_lineage_and_leaves_outer_transaction_usable(
        self, db_session: Session, project: Project
    ) -> None:
        """A missing run fails closed while its savepoint leaves the outer
        transaction usable for the caller's rollback or audit handling."""
        entity = _entity(db_session, project)
        fake_run_id = uuid.uuid4()  # no PipelineRun row matches

        with pytest.raises(ValueError, match="missing pipeline run"):
            _emit_entity_lineage(
                db_session,
                run_id=fake_run_id,
                entity_id=entity.id,
                document_id=str(uuid.uuid4()),
                action="create",
            )
        db_session.commit()

        # Entity row survives — the lineage write failure didn't
        # leak into the entity's own write.
        assert db_session.get(Entity, entity.id) is not None
        # And no lineage rows leaked into the final state.
        assert (
            db_session.scalars(
                select(PipelineRunOutput).where(PipelineRunOutput.pipeline_run_id == fake_run_id)
            ).first()
            is None
        )
