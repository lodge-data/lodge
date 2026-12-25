"""Two sessions merging into one entity both count: the counter is not read-modify-write."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.registry.core import merge_entity
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    AssetSelection,
    ProjectionEnvelope,
    start_projection_run,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


@pytest.fixture
def committed_entity(engine):
    with Session(engine) as session, schema_owner(session):
        owner = User(email=f"mention-race-{uuid.uuid4()}@test.local", display_name="Mention race")
        session.add(owner)
        session.flush()
        project = Project(name="Mention race", owner_id=owner.id)
        session.add(project)
        session.flush()
        entity = Entity(
            project_id=project.id,
            entity_type="account",
            canonical_name="Acme",
            aliases=["Acme"],
            source_documents=[],
            mention_count=1,
        )
        session.add(entity)
        session.flush()
        ids = (entity.id, project.id, owner.id)
        session.commit()
    try:
        yield ids
    finally:
        with Session(engine) as session, schema_owner(session):
            session.execute(text("DELETE FROM projects WHERE id = :id"), {"id": ids[1]})
            session.execute(text("DELETE FROM users WHERE id = :id"), {"id": ids[2]})
            session.commit()


def _envelope(session: Session, project_id: uuid.UUID) -> ProjectionEnvelope:
    _run, envelope = start_projection_run(
        session,
        tenant_id=None,
        project_id=project_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_projector",
        write_scope="test",
    )
    return envelope


def test_two_sessions_merging_into_one_entity_both_count(engine, committed_entity) -> None:
    entity_id, project_id, _owner = committed_entity
    first, second = Session(engine), Session(engine)
    try:
        for session in (first, second):
            session.execute(text("SET LOCAL ROLE NONE"))  # the schema owner reads the entity
        # Both sessions read the entity before either merges: a counter kept by
        # reading it, adding one and writing it back would end at 2, not 3.
        seen_first, seen_second = first.get(Entity, entity_id), second.get(Entity, entity_id)
        assert seen_first.mention_count == seen_second.mention_count == 1
        for session, entity, name, document in (
            (first, seen_first, "Acme Corp", str(uuid.uuid4())),
            (second, seen_second, "ACME", str(uuid.uuid4())),
        ):
            merge_entity(
                session,
                entity,
                name,
                source_document_id=document,
                projection_envelope=_envelope(session, project_id),
            )
            session.commit()
    finally:
        first.close()
        second.close()
    with Session(engine) as check, schema_owner(check):
        row = check.execute(
            text(
                "SELECT mention_count, aliases, cardinality(source_documents) "
                "FROM entities WHERE id = :id"
            ),
            {"id": entity_id},
        ).one()
    assert row[0] == 3
    assert sorted(row[1]) == ["ACME", "Acme", "Acme Corp"]
    assert row[2] == 2


def test_the_same_document_counts_once_across_sessions(engine, committed_entity) -> None:
    entity_id, project_id, _owner = committed_entity
    document = str(uuid.uuid4())
    for name in ("Acme Corp", "ACME"):
        with Session(engine) as session:
            session.execute(text("SET LOCAL ROLE NONE"))
            merge_entity(
                session,
                session.get(Entity, entity_id),
                name,
                source_document_id=document,
                projection_envelope=_envelope(session, project_id),
            )
            session.commit()
    with Session(engine) as check, schema_owner(check):
        count = check.execute(
            text("SELECT mention_count FROM entities WHERE id = :id"), {"id": entity_id}
        ).scalar_one()
    assert count == 2


def _unit_envelope(project_id: uuid.UUID) -> ProjectionEnvelope:
    return ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=None,
        source=AssetSelection(asset_kind=AssetKind.DOCUMENT, asset_id=uuid.uuid4()),
        projector_id="test_projector",
        write_scope="test",
    )


def test_a_unit_entity_with_no_row_still_counts_in_memory() -> None:
    entity = Entity(id=uuid.uuid4(), project_id=uuid.uuid4(), entity_type="a", canonical_name="A")
    merge_entity(
        MagicMock(),
        entity,
        "B",
        source_document_id="",
        projection_envelope=_unit_envelope(entity.project_id),
    )
    assert entity.mention_count == 2
