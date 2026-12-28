"""A linked project's hosted-app reads have an exact version over every project its links reach.

Migration 0907 gave a project with cross-project links no version, so no read of an
app on it was ever cached. The version now moves on a committed change in any project
the links reach, in either direction, and on nothing outside them.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.api.public_apps.viewer_read_cache import READ_INPUTS
from backend.tests.integration.access.test_cross_project_link_access import (
    Links,
    _insert_edge,
    _insert_entity,
)
from backend.tests.support.project_read_world import ProjectReadWorld

pytest_plugins = ("backend.tests.integration.access.test_cross_project_link_access",)
pytestmark = pytest.mark.integration


def _fence(engine: Engine, project: uuid.UUID) -> str | None:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT public.lodge_public_app_read_fence(:project, CAST(:inputs AS text[]))"),
            {"project": project, "inputs": list(READ_INPUTS)},
        ).scalar_one()


def _run(owner_engine: Engine, statement: str, **params) -> None:
    with owner_engine.begin() as connection:
        assert connection.execute(text(statement), params).rowcount


def test_a_linked_project_is_versioned_over_both_ends_of_its_links(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    def fences() -> tuple[str | None, str | None]:
        return _fence(engine, world.project_b), _fence(engine, world.project_a)

    start = fences()
    assert all(start)
    assert fences() == start

    # The linking project shows the linked record's name; the linked one is shown the link.
    _run(
        owner_engine,
        "UPDATE entities SET canonical_name = 'Renamed' WHERE project_id = :project",
        project=world.project_a,
    )
    renamed = fences()
    _run(
        owner_engine,
        "UPDATE entity_relationships SET properties = '{\"since\": 2026}' WHERE id = :edge",
        edge=links.b_to_a,
    )
    relinked = fences()

    assert all(renamed) and all(relinked)
    assert renamed[0] != start[0] and renamed[1] != start[1]
    assert relinked[0] != renamed[0] and relinked[1] != renamed[1]


def test_a_project_joined_by_a_new_link_joins_the_version(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    third = uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects SELECT * FROM jsonb_populate_record(NULL::projects, "
                "(SELECT to_jsonb(p) || jsonb_build_object('id', CAST(:id AS text), 'name', "
                "CAST(:id AS text), 'active_entity_graph_revision_id', NULL) "
                "FROM projects p WHERE p.id = :source))"
            ),
            {"id": str(third), "source": world.project_a},
        )
        far = _insert_entity(connection, third, world.tenant)
    rename = "UPDATE entities SET canonical_name = gen_random_uuid()::text WHERE id = :id"
    try:
        before = _fence(engine, world.project_a)
        _run(owner_engine, rename, id=far)
        unlinked = _fence(engine, world.project_a)
        with owner_engine.begin() as connection:
            near = _insert_entity(connection, world.project_b, world.tenant)
            _insert_edge(connection, world.project_b, world.tenant, near, far, "reaches")
        linked = _fence(engine, world.project_a)
        _run(owner_engine, rename, id=far)
        changed = _fence(engine, world.project_a)
    finally:
        with owner_engine.begin() as connection:
            for statement in (
                "DELETE FROM entity_relationships WHERE to_entity_id = :far",
                "DELETE FROM entities WHERE project_id = :third",
                "DELETE FROM projects WHERE id = :third",
            ):
                connection.execute(
                    text(statement),
                    {"far": far} if ":far" in statement else {"third": third},
                )

    # A project no link reaches changes nothing; the same write moves the version
    # once project B links to it, though project A never names it.
    assert before == unlinked
    assert len({before, linked, changed}) == 3 and all((linked, changed))


@pytest.mark.parametrize("end", ["project_a", "project_b"])
def test_a_controlled_project_anywhere_in_the_links_is_computed_every_time(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links, end: str
) -> None:
    _run(
        owner_engine,
        "UPDATE projects SET ferpa_protected = true WHERE id = :project",
        project=getattr(world, end),
    )

    assert _fence(engine, world.project_a) is None
    assert _fence(engine, world.project_b) is None


def test_a_transaction_that_wrote_a_linked_project_gets_no_version(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    with owner_engine.connect() as connection:
        connection.execute(
            text("UPDATE entities SET canonical_name = 'Draft' WHERE project_id = :project"),
            {"project": world.project_a},
        )
        fence = connection.execute(
            text("SELECT public.lodge_public_app_read_fence(:project, CAST(:inputs AS text[]))"),
            {"project": world.project_b, "inputs": list(READ_INPUTS)},
        ).scalar_one()
        connection.rollback()

    assert fence is None
