"""``active_entities_for_project`` per-document ``source_document_id`` filter.

The extraction console shows every entity a document contributed to. That must
happen server-side (over the full graph), not by client-filtering a capped
project-wide slice, so the read model exposes a ``source_document_id`` filter
that matches the document id against each entity's ``source_documents`` union.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.read_model_entities import active_entities_for_project


def _entity(
    session: Session,
    project: Project,
    *,
    name: str,
    source_documents: list[str],
    mention_count: int = 1,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        source_documents=source_documents,
        mention_count=mention_count,
    )
    session.add(entity)
    session.commit()
    return entity


def test_source_document_id_filters_to_contributing_entities(
    db_session: Session, project: Project
) -> None:
    doc_a = str(uuid.uuid4())
    doc_b = str(uuid.uuid4())
    from_a = _entity(db_session, project, name="Ada", source_documents=[doc_a])
    shared = _entity(db_session, project, name="Grace", source_documents=[doc_a, doc_b])
    _entity(db_session, project, name="Linus", source_documents=[doc_b])
    _entity(db_session, project, name="Orphan", source_documents=[])

    scoped = active_entities_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_document_id=uuid.UUID(doc_a),
        limit=100,
    )
    assert {e.id for e in scoped} == {from_a.id, shared.id}


def test_no_filter_returns_all_active_entities(
    db_session: Session, project: Project
) -> None:
    doc = str(uuid.uuid4())
    a = _entity(db_session, project, name="Ada", source_documents=[doc])
    b = _entity(db_session, project, name="Orphan", source_documents=[])

    everyone = active_entities_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        limit=100,
    )
    assert {a.id, b.id} <= {e.id for e in everyone}
