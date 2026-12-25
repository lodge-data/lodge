"""Cleanup behavior tests for the entities asset."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.entities import materialize_entities
from backend.modules.assets import AssetKind
from backend.tests.unit.asset_entities.helpers import make_context, make_doc, seed_chunks

pytestmark = pytest.mark.unit


class TestContributionCleanup:
    def test_removes_prior_document_contribution_before_rerun(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["fresh chunk"])
        other_doc = str(uuid.uuid4())
        entity = Entity(
            project_id=project.id,
            entity_type="person",
            canonical_name="Alice",
            aliases=["Alice"],
            mention_count=3,
            source_documents=[str(doc.id), other_doc],
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
            EntityDocumentContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                document_id=doc.id,
                entity_id=entity.id,
                mention_count=2,
            )
        )
        db_session.commit()

        result = materialize_entities(context=make_context(db_session, str(doc.id)))

        db_session.refresh(entity)
        assert entity.source_documents == [other_doc]
        assert entity.mention_count == 1
        assert entity.archived_at is None
        assert result["cleanup"]["entities_cleaned"] == 1
        assert db_session.scalars(select(EntityDocumentContribution)).all() == []

    def test_archives_doc_only_entity_after_cleanup(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["fresh chunk"])
        entity = Entity(
            project_id=project.id,
            entity_type="organization",
            canonical_name="Solo",
            aliases=["Solo"],
            mention_count=1,
            source_documents=[str(doc.id)],
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
            EntityDocumentContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                document_id=doc.id,
                entity_id=entity.id,
                mention_count=1,
            )
        )
        db_session.commit()

        result = materialize_entities(context=make_context(db_session, str(doc.id)))

        db_session.refresh(entity)
        assert entity.source_documents == []
        assert entity.mention_count == 0
        assert entity.archived_at is not None
        assert result["cleanup"]["entities_archived"] == 1

    def test_legacy_cleanup_uses_doc_entity_edges(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["fresh chunk"])
        entity = Entity(
            project_id=project.id,
            entity_type="place",
            canonical_name="Legacy",
            aliases=["Legacy"],
            mention_count=2,
            source_documents=[str(doc.id)],
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
            AssetEdge(
                tenant_id=project.tenant_id,
                upstream_kind=AssetKind.DOCUMENT.value,
                upstream_id=doc.id,
                downstream_kind=AssetKind.ENTITY.value,
                downstream_id=entity.id,
                edge_type="produces",
            )
        )
        db_session.commit()

        result = materialize_entities(context=make_context(db_session, str(doc.id)))

        db_session.refresh(entity)
        assert entity.source_documents == []
        assert entity.mention_count == 1
        assert entity.archived_at is not None
        assert result["cleanup"]["legacy"] == 1
        edges = db_session.scalars(
            select(AssetEdge).where(col(AssetEdge.downstream_id) == entity.id)
        ).all()
        assert edges == []

    def test_failed_batches_propagated(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["chunk content"])
        fake_resolver.return_value = {
            "created": 2,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [
                {"batch": 1, "chunk_range": "1-5", "error": "timeout"},
            ],
        }
        ctx = make_context(db_session, partition_key=str(doc.id))

        result = materialize_entities(context=ctx)

        assert result["entities_created"] == 2
        assert len(result["failed_batches"]) == 1
        assert result["failed_batches"][0]["error"] == "timeout"


class TestExtractionFailureSemantics:
    def test_categorical_extraction_failure_fails_the_run(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        """failed_batches with ZERO output = a failed materialization, not a
        zero-entity success (regression: a disk-full incident recorded 1,314
        empty extractions as successes)."""

        import pytest

        from backend.models.knowledge.ontology_projections import OntologyProjectionRun
        from backend.modules.asset_graph.assets.entities import EntitiesError

        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["chunk content"])
        fake_resolver.return_value = {
            "created": 0,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [
                "extraction_failed: FileNotFoundError: no space left",
            ],
        }
        ctx = make_context(db_session, partition_key=str(doc.id))

        with pytest.raises(EntitiesError, match="extraction failed with no output"):
            materialize_entities(context=ctx)

        run = (
            db_session.query(OntologyProjectionRun)
            .filter(OntologyProjectionRun.source_asset_id == doc.id)
            .order_by(OntologyProjectionRun.started_at.desc())
            .first()
        )
        assert run is not None
        assert run.status == "failed"

    def test_partial_failure_with_output_still_completes(
        self,
        db_session: Session,
        project: Project,
        fake_resolver,
        fake_session_factory,
    ) -> None:
        """Partial failures that still produced entities remain completed runs
        (drop counts surface through failed_batches/funnel, not a hard fail)."""

        doc = make_doc(db_session, project)
        seed_chunks(db_session, doc, ["chunk content"])
        fake_resolver.return_value = {
            "created": 3,
            "merged": 0,
            "relationships": 0,
            "failed_batches": ["chunk 2: timeout"],
        }
        ctx = make_context(db_session, partition_key=str(doc.id))

        result = materialize_entities(context=ctx)

        assert result["entities_created"] == 3
        assert len(result["failed_batches"]) == 1
