"""A cross-project link is visible only to a reader of its project who also sees both endpoints.

Every read is a bare statement with no project filter, issued as the runtime role under a
principal and a tenant: the application's own checks are bypassed, so each assertion is the
database policy.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from backend.core.middleware.principal_context import AccessPrincipal
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    project_read_world,
    rows_seen,
)

pytestmark = pytest.mark.integration

ALL_EDGES = "SELECT id FROM entity_relationships"
ALL_PROJECTION_EDGES = "SELECT id FROM network_graph_projection_edges"
ALL_PROJECTION_NODES = "SELECT id FROM network_graph_projection_nodes"


@dataclass
class Links:
    inside_b: uuid.UUID
    b_to_a: uuid.UUID
    projection_b: uuid.UUID
    projection_edge: uuid.UUID
    foreign_node: uuid.UUID
    own_node: uuid.UUID


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


def _insert_entity(connection, project: uuid.UUID, tenant: uuid.UUID) -> uuid.UUID:
    entity = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
            "created_at, updated_at) VALUES (:id, :project, :tenant, 'thing', :name, now(), now())"
        ),
        {"id": entity, "project": project, "tenant": tenant, "name": f"E {entity}"},
    )
    return entity


def _insert_edge(connection, project, tenant, source, target, kind) -> uuid.UUID:
    edge = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
            "to_entity_id, relationship_type, properties, created_at, updated_at) VALUES "
            "(:id, :project, :tenant, :source, :target, :kind, '{}', now(), now())"
        ),
        {
            "id": edge,
            "project": project,
            "tenant": tenant,
            "source": source,
            "target": target,
            "kind": kind,
        },
    )
    return edge


@pytest.fixture
def links(owner_engine: Engine, world: ProjectReadWorld) -> Iterator[Links]:
    """Project B holds a link to an entity of project A, and a projection that draws it."""

    w = world
    with owner_engine.begin() as connection:
        b_one = _insert_entity(connection, w.project_b, w.tenant)
        b_two = _insert_entity(connection, w.project_b, w.tenant)
        a_one = _insert_entity(connection, w.project_a, w.tenant)
        inside_b = _insert_edge(connection, w.project_b, w.tenant, b_one, b_two, "within")
        b_to_a = _insert_edge(connection, w.project_b, w.tenant, b_one, a_one, "reaches")
        projection = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO network_graph_projections (id, tenant_id, project_id, "
                "graph_signature, layout_algorithm) VALUES (:id, :tenant, :project, 'sig', 'x')"
            ),
            {"id": projection, "tenant": w.tenant, "project": w.project_b},
        )
        edge_id = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO network_graph_projection_edges (id, tenant_id, projection_id, "
                "relationship_id, from_entity_id, to_entity_id, relationship_type, lod_rank) "
                "VALUES (:id, :tenant, :projection, :rel, :source, :target, 'reaches', 1)"
            ),
            {
                "id": edge_id,
                "tenant": w.tenant,
                "projection": projection,
                "rel": b_to_a,
                "source": b_one,
                "target": a_one,
            },
        )
        nodes = {}
        for entity, owner in ((b_one, None), (a_one, w.project_a)):
            node = uuid.uuid4()
            connection.execute(
                text(
                    "INSERT INTO network_graph_projection_nodes (id, tenant_id, projection_id, "
                    "entity_id, entity_project_id, x, y, lod_rank) VALUES "
                    "(:id, :tenant, :projection, :entity, :owner, 0, 0, 1)"
                ),
                {
                    "id": node,
                    "tenant": w.tenant,
                    "projection": projection,
                    "entity": entity,
                    "owner": owner,
                },
            )
            nodes[owner is None] = node
    yield Links(inside_b, b_to_a, projection, edge_id, nodes[False], nodes[True])
    with owner_engine.begin() as connection:
        for table in (
            "network_graph_projection_edges",
            "network_graph_projection_nodes",
            "network_graph_projections",
            "entity_relationships",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE tenant_id = :tenant OR tenant_id = :other"),
                {"tenant": w.tenant, "other": w.other_tenant},
            )


def _as(user: uuid.UUID) -> AccessPrincipal:
    return AccessPrincipal("user", str(user))


def _seen(engine: Engine, w: ProjectReadWorld, user: uuid.UUID, sql: str) -> set[uuid.UUID]:
    return rows_seen(engine, _as(user), w.tenant, sql)


def test_the_edge_stamp_names_the_project_the_endpoint_belongs_to(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    with owner_engine.connect() as connection:
        stamped = connection.execute(
            text(
                "SELECT from_entity_project_id, to_entity_project_id FROM entity_relationships "
                "WHERE id = :id"
            ),
            {"id": links.b_to_a},
        ).one()
        projected = connection.execute(
            text(
                "SELECT from_entity_project_id, to_entity_project_id "
                "FROM network_graph_projection_edges WHERE id = :id"
            ),
            {"id": links.projection_edge},
        ).one()
    assert tuple(stamped) == (None, world.project_a)
    assert tuple(projected) == (None, world.project_a)


def test_a_reader_of_both_projects_sees_the_link(
    engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    for reader in (world.owner, world.tenant_role_holder):
        seen = _seen(engine, world, reader, ALL_EDGES)
        assert {links.inside_b, links.b_to_a} <= seen, reader


def test_a_reader_of_the_linking_project_alone_does_not_see_the_link(
    engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    seen = _seen(engine, world, world.group_member, ALL_EDGES)
    assert links.inside_b in seen
    assert links.b_to_a not in seen


def test_a_reader_of_the_target_project_alone_does_not_see_the_link(
    engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    seen = _seen(engine, world, world.member, ALL_EDGES)
    assert links.b_to_a not in seen and links.inside_b not in seen


def test_the_projection_hides_the_foreign_edge_and_node_from_a_reader_without_the_project(
    engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    narrow = _seen(engine, world, world.group_member, ALL_PROJECTION_EDGES)
    assert links.projection_edge not in narrow
    nodes = _seen(engine, world, world.group_member, ALL_PROJECTION_NODES)
    assert links.own_node in nodes
    assert links.foreign_node not in nodes
    wide = _seen(engine, world, world.tenant_role_holder, ALL_PROJECTION_EDGES)
    assert links.projection_edge in wide
    assert links.foreign_node in _seen(
        engine, world, world.tenant_role_holder, ALL_PROJECTION_NODES
    )


def test_a_writer_cannot_link_to_a_project_they_cannot_read(
    engine: Engine, world: ProjectReadWorld, links: Links, owner_engine: Engine
) -> None:
    with owner_engine.begin() as connection:
        target = _insert_entity(connection, world.project_a, world.tenant)
        source = _insert_entity(connection, world.project_b, world.tenant)
    from sqlalchemy.orm import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        Session(engine) as session,
        tenant_scope(world.tenant),
        principal_scope(_as(world.group_member)),
    ):
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
                    "to_entity_id, relationship_type, properties, created_at, updated_at) VALUES "
                    "(gen_random_uuid(), :project, :tenant, :source, :target, 'reaches', '{}', "
                    "now(), now())"
                ),
                {
                    "project": world.project_b,
                    "tenant": world.tenant,
                    "source": source,
                    "target": target,
                },
            )
        session.rollback()


def test_the_edge_guard_accepts_a_projection_edge_of_another_project_in_the_tenant(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    """A projection of project A may hold an edge whose relationship belongs to project B."""

    with owner_engine.begin() as connection:
        projection_a = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO network_graph_projections (id, tenant_id, project_id, "
                "graph_signature, layout_algorithm) VALUES (:id, :tenant, :project, 'sig', 'x')"
            ),
            {"id": projection_a, "tenant": world.tenant, "project": world.project_a},
        )
        entities = connection.execute(
            text("SELECT from_entity_id, to_entity_id FROM entity_relationships WHERE id = :id"),
            {"id": links.b_to_a},
        ).one()
        connection.execute(
            text(
                "INSERT INTO network_graph_projection_edges (id, tenant_id, projection_id, "
                "relationship_id, from_entity_id, to_entity_id, relationship_type, lod_rank) "
                "VALUES (gen_random_uuid(), :tenant, :projection, :rel, :source, :target, "
                "'reaches', 1)"
            ),
            {
                "tenant": world.tenant,
                "projection": projection_a,
                "rel": links.b_to_a,
                "source": entities[0],
                "target": entities[1],
            },
        )


def test_the_edge_guard_refuses_a_relationship_of_another_tenant(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    with owner_engine.begin() as connection:
        outsider_entity = _insert_entity(connection, world.foreign, world.other_tenant)
        other_entity = _insert_entity(connection, world.foreign, world.other_tenant)
        outsider_edge = _insert_edge(
            connection, world.foreign, world.other_tenant, outsider_entity, other_entity, "x"
        )
    with pytest.raises(DBAPIError, match="another (project|tenant)"):
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO network_graph_projection_edges (id, tenant_id, projection_id, "
                    "relationship_id, from_entity_id, to_entity_id, relationship_type, lod_rank) "
                    "VALUES (gen_random_uuid(), :tenant, :projection, :rel, :source, :target, "
                    "'x', 1)"
                ),
                {
                    "tenant": world.tenant,
                    "projection": links.projection_b,
                    "rel": outsider_edge,
                    "source": outsider_entity,
                    "target": other_entity,
                },
            )
