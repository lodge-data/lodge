"""A mention that adds a name updates the record; another mention of a known name does not."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.ontology.registry.mention_counts import record_mention
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="supplier",
        canonical_name="Badger Steel Supply",
        aliases=["Badger Steel Supply"],
        properties={},
        mention_count=1,
        context_summary="",
    )
    session.add(entity)
    session.commit()
    return entity


def test_a_new_alias_advances_updated_at(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    before = entity.updated_at

    record_mention(db_session, entity, alias="Badger Steel", document="po-1", count=True)

    assert "Badger Steel" in entity.aliases
    assert entity.updated_at > before


def test_a_known_alias_leaves_updated_at_alone(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    before = entity.updated_at

    record_mention(db_session, entity, alias="Badger Steel Supply", document="po-2", count=True)

    assert entity.mention_count == 2
    assert entity.updated_at == before
