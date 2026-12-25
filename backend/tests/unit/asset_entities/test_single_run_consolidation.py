"""One projection run per document: extraction writes into the asset run.

``persist_document_extraction`` historically opened a SECOND projection run
per document (trigger ``single_pass_extraction``) that was never completed,
leaving immortal ``running`` rows and splitting contributions away from the
run the UI shows. The asset-level run's envelope now threads through
``resolve_single_pass_document`` so extraction produces exactly one run row,
every graph write points at it, and it completes with the funnel stamped.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.extraction.single_pass import persist_document_extraction
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets import entities as entities_module
from backend.modules.asset_graph.assets.entities import materialize_entities
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.foundry.records import (
    DocumentExtraction,
    EntityRecord,
    RecordRelation,
)
from backend.tests.unit.asset_entities.helpers import make_context, make_doc, seed_chunks

pytestmark = pytest.mark.unit


def _seed_vocabulary(db_session: Session, project: Project) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
        description="An individual human being.",
    )
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="organization",
        display_name="Organization",
        description="A company, agency, or other organization.",
    )
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    db_session.commit()


def _canned_extraction(document_id: str) -> DocumentExtraction:
    return DocumentExtraction(
        document_id=document_id,
        records=[
            EntityRecord(record_id="p1", canonical_name="Jane Roe", entity_type="person"),
            EntityRecord(record_id="o1", canonical_name="Acme Corp", entity_type="organization"),
        ],
        relations=[
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Jane works at Acme.",
            ),
        ],
        extractor={"kind": "test", "model": "fake", "prompt_version": "t1"},
    )


def test_extraction_produces_exactly_one_completed_run(
    db_session: Session,
    project: Project,
    fake_session_factory,
) -> None:
    """The real persistence path, driven through ``materialize_entities`` with
    the envelope threaded: ONE run row, contributions point at it, it
    completes with the funnel stamped."""

    _seed_vocabulary(db_session, project)
    doc = make_doc(db_session, project)
    seed_chunks(db_session, doc, ["Jane Roe works at Acme Corp."])

    async def _resolver(
        *,
        project_id: uuid.UUID,
        chunks: list[dict],
        session_factory: Any,
        projection_envelope: Any = None,
        **_: Any,
    ) -> dict:
        assert projection_envelope is not None, "asset must thread its run envelope"
        with session_factory() as session:
            result = persist_document_extraction(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
                document_id=uuid.UUID(str(chunks[0]["document_id"])),
                extraction=_canned_extraction(str(chunks[0]["document_id"])),
                embedding=None,
                projection_envelope=projection_envelope,
            )
            session.commit()
        return result

    entities_module._resolve_fn = _resolver
    result = materialize_entities(context=make_context(db_session, str(doc.id)))

    runs = db_session.scalars(
        select(OntologyProjectionRun).where(
            col(OntologyProjectionRun.source_asset_id) == doc.id
        )
    ).all()
    assert len(runs) == 1, "extraction must not open a second per-document run"
    run = runs[0]
    assert str(run.id) == result["projection_run_id"]
    assert run.status == "completed"
    assert run.completed_at is not None
    assert run.trigger_kind == "asset:entities"

    # Every graph write points at THE one run.
    entity_run_ids = {
        row.projection_run_id
        for row in db_session.scalars(
            select(Entity).where(col(Entity.project_id) == project.id)
        ).all()
    }
    assert entity_run_ids == {run.id}
    relationship_run_ids = {
        row.projection_run_id
        for row in db_session.scalars(
            select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
        ).all()
    }
    assert relationship_run_ids == {run.id}
    contribution_run_ids = {
        row.projection_run_id
        for row in db_session.scalars(
            select(OntologyRelationshipContribution).where(
                col(OntologyRelationshipContribution.project_id) == project.id
            )
        ).all()
    }
    assert contribution_run_ids == {run.id}

    # The funnel persisted with the run: metadata dict + stamped integers.
    assert run.metadata_json["funnel"]["records_parsed"] == 2
    assert run.records_extracted == 2
    assert run.records_parsed == 2
    assert run.entities_bound == 2
    assert run.entities_unbound == 0
    assert run.relations_parsed == 1
    assert run.edges_created == 1
    # Output counts stamped at completion.
    assert run.entity_count == 2
    assert run.relationship_count == 1
    assert run.relationship_contribution_count == 1


def test_no_running_runs_left_behind_after_extraction(
    db_session: Session,
    project: Project,
    fake_session_factory,
) -> None:
    _seed_vocabulary(db_session, project)
    doc = make_doc(db_session, project)
    seed_chunks(db_session, doc, ["Jane Roe works at Acme Corp."])

    async def _resolver(
        *,
        project_id: uuid.UUID,
        chunks: list[dict],
        session_factory: Any,
        projection_envelope: Any = None,
        **_: Any,
    ) -> dict:
        with session_factory() as session:
            result = persist_document_extraction(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
                document_id=uuid.UUID(str(chunks[0]["document_id"])),
                extraction=_canned_extraction(str(chunks[0]["document_id"])),
                embedding=None,
                projection_envelope=projection_envelope,
            )
            session.commit()
        return result

    entities_module._resolve_fn = _resolver
    materialize_entities(context=make_context(db_session, str(doc.id)))

    running = db_session.scalars(
        select(OntologyProjectionRun)
        .where(col(OntologyProjectionRun.project_id) == project.id)
        .where(col(OntologyProjectionRun.status) == "running")
    ).all()
    assert running == []
