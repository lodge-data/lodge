"""Two independent transactions creating the same identifier yield one entity."""

from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.projects.projects import Project
from backend.modules.ontology.identifier_claims.manual_identifiers import (
    ManualIdentifier,
    find_or_lock_identified_entity,
)
from backend.tests.support.acting_person import acting_as
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


@pytest.fixture
def committed_project(engine):
    # Separate sessions need committed fixtures, outside db_session's savepoint.
    namespace_name = f"race_{uuid.uuid4().hex[:8]}"
    with Session(engine) as session:
        owner = User(
            email=f"id-race-{uuid.uuid4()}@test.local",
            display_name="Race",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        session.add(owner)
        session.flush()
        project = Project(
            name="Identifier race", owner_id=owner.id, tenant_id=DEFAULT_TEST_TENANT_ID
        )
        namespace = IdentityNamespace(name=namespace_name, display_name="Race")
        session.add_all([project, namespace])
        session.flush()
        ids = (project.id, owner.id, namespace.id)
        session.commit()
    try:
        yield ids, namespace_name
    finally:
        project_id, owner_id, namespace_id = ids
        with Session(engine) as session:
            session.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
            session.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner_id})
            session.execute(
                text("DELETE FROM identity_namespaces WHERE id = :id"), {"id": namespace_id}
            )
            session.commit()


def test_second_creator_waits_and_then_sees_the_first_entity(engine, committed_project):
    (project_id, owner_id, namespace_id), namespace_name = committed_project
    identifiers = [ManualIdentifier(namespace_name, "A-1", "a-1")]

    def lookup(session: Session) -> Entity | None:
        return find_or_lock_identified_entity(
            session,
            tenant_id=DEFAULT_TEST_TENANT_ID,
            project_id=project_id,
            entity_type="team",
            identifiers=identifiers,
        )

    seen: list[uuid.UUID | None] = []

    def second_creator() -> None:
        # A new thread starts outside the caller's scope.
        with acting_as(owner_id, DEFAULT_TEST_TENANT_ID), Session(engine) as session:
            found = lookup(session)
            seen.append(found.id if found is not None else None)
            session.rollback()

    with acting_as(owner_id, DEFAULT_TEST_TENANT_ID), Session(engine) as first:
        assert lookup(first) is None  # holds the value lock until COMMIT
        waiter = threading.Thread(target=second_creator)
        waiter.start()
        waiter.join(timeout=0.5)
        assert waiter.is_alive(), "the second creator must wait for the first to commit"
        entity = Entity(project_id=project_id, entity_type="team", canonical_name="Badgers")
        first.add(entity)
        first.flush()
        first.add(
            EntityIdentifierClaim(
                project_id=project_id,
                entity_id=entity.id,
                entity_type_name="team",
                namespace_id=namespace_id,
                namespace_name=namespace_name,
                raw_value="A-1",
                normalized_value="a-1",
            )
        )
        entity_id = entity.id
        first.commit()
    waiter.join(timeout=10)
    assert not waiter.is_alive()
    assert seen == [entity_id]
