"""A branch merge that deletes Main entities cannot race a new link into them.

The merge locks the entities it deletes before it looks for links from other
projects. A link written meanwhile waits on that lock, so the probe never misses
it. A record that still references a deleted row stops the merge with a clear
error instead of a raw foreign-key failure.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.modules.project_branches import merge_layered_flip
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.tests.integration.access.test_cross_project_link_access import (
    _insert_edge,
    _insert_entity,
)
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import TYPE_NAME, build_world
from backend.tests.support.project_read_world import ProjectReadWorld

pytest_plugins = ("backend.tests.integration.access.test_cross_project_link_access",)
pytestmark = pytest.mark.integration


def _deleted(entity_id: uuid.UUID) -> MergeCommitEntry:
    return MergeCommitEntry(
        id=uuid.uuid4(),
        resource_kind="entity",
        resource_id=entity_id,
        logical_resource_id=entity_id,
        display_name="Ravens",
        change_type="deleted",
        fingerprint="",
    )


def _ignore(_name: str, _count: int) -> None:
    return None


def test_the_merge_locks_deleted_entities_before_probing_for_links(
    owner_engine: Engine, world: ProjectReadWorld, monkeypatch
) -> None:
    with owner_engine.begin() as connection:
        source = _insert_entity(connection, world.project_b, world.tenant)
        target = _insert_entity(connection, world.project_a, world.tenant)
    probe = merge_layered_flip.inbound_links_for_entities
    probed: list[list[uuid.UUID]] = []

    def link_while_probing(session: Session, ids: list[uuid.UUID]):
        def link() -> None:
            with owner_engine.begin() as connection:
                connection.execute(text("SET LOCAL lock_timeout = '300ms'"))
                _insert_edge(connection, world.project_b, world.tenant, source, target, "reaches")

        with ThreadPoolExecutor(max_workers=1) as executor:
            with pytest.raises(DBAPIError, match="lock timeout"):
                executor.submit(link).result(timeout=10)
        probed.append(list(ids))
        return probe(session, ids)

    monkeypatch.setattr(merge_layered_flip, "inbound_links_for_entities", link_while_probing)
    with Session(owner_engine) as session:
        merge_layered_flip._delete_tombstoned(session, [_deleted(target)], _ignore, actor_id=None)
        session.commit()

    assert probed == [[target]]
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT count(*) FROM entities WHERE id = :id"), {"id": target})
            == 0
        )
        assert (
            connection.scalar(
                text("SELECT reason FROM entity_tombstones WHERE entity_id = :id"), {"id": target}
            )
            == "deleted_by_branch_merge"
        )


def test_a_row_still_referenced_stops_the_merge_with_a_clear_error(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    create_relationship(
        db_session,
        world.home.id,
        world.person.id,
        world.team.id,
        TYPE_NAME,
        projection_envelope=projection_envelope(db_session, world.home),
    )
    db_session.commit()

    with pytest.raises(ValueError, match="still referenced by another record"):
        merge_layered_flip._delete_tombstoned(
            db_session, [_deleted(world.person.id)], _ignore, actor_id=None
        )

    # The refusal rolled back only its own savepoint.
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM entities WHERE id = :id"), {"id": world.person.id}
        )
        == 1
    )
    db_session.rollback()
