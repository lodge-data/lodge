"""Cross-project stamps are written by the database, and the definers answer only readers.

Project B links to an entity of project A. The group member reads B only; the tenant role
holder reads both. Rows are written as the schema owner, where triggers still run, and
every read is a bare statement as the runtime role under a real principal, so each
assertion is the database's own decision.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    project_read_world,
    rows_seen,
)

pytestmark = pytest.mark.integration


@dataclass
class Linked:
    a_entity: uuid.UUID
    b_entity: uuid.UUID
    b_to_a: uuid.UUID
    projection: uuid.UUID
    projection_edge: uuid.UUID


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


def _entity(connection, project: uuid.UUID, tenant: uuid.UUID) -> uuid.UUID:
    entity = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
            "created_at, updated_at) VALUES (:id, :project, :tenant, 'thing', :name, now(), now())"
        ),
        {"id": entity, "project": project, "tenant": tenant, "name": f"E {entity}"},
    )
    return entity


def _projection(connection, project: uuid.UUID, tenant: uuid.UUID) -> uuid.UUID:
    projection = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO network_graph_projections (id, tenant_id, project_id, "
            "graph_signature, layout_algorithm) VALUES (:id, :tenant, :project, 'sig', 'x')"
        ),
        {"id": projection, "tenant": tenant, "project": project},
    )
    return projection


@pytest.fixture
def linked(owner_engine: Engine, world: ProjectReadWorld) -> Iterator[Linked]:
    w = world
    with owner_engine.begin() as connection:
        a_entity = _entity(connection, w.project_a, w.tenant)
        b_entity = _entity(connection, w.project_b, w.tenant)
        b_to_a = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
                "to_entity_id, relationship_type, properties, created_at, updated_at) VALUES "
                "(:id, :project, :tenant, :source, :target, 'reaches', '{}', now(), now())"
            ),
            {
                "id": b_to_a,
                "project": w.project_b,
                "tenant": w.tenant,
                "source": b_entity,
                "target": a_entity,
            },
        )
        projection = _projection(connection, w.project_b, w.tenant)
        edge = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO network_graph_projection_edges (id, tenant_id, projection_id, "
                "relationship_id, from_entity_id, to_entity_id, relationship_type, lod_rank) "
                "VALUES (:id, :tenant, :projection, :rel, :source, :target, 'reaches', 1)"
            ),
            {
                "id": edge,
                "tenant": w.tenant,
                "projection": projection,
                "rel": b_to_a,
                "source": b_entity,
                "target": a_entity,
            },
        )
    yield Linked(a_entity, b_entity, b_to_a, projection, edge)
    _clean(owner_engine, w)


def _clean(owner_engine: Engine, w: ProjectReadWorld) -> None:
    with owner_engine.begin() as connection:
        for table in (
            "ontology_relationship_contributions",
            "network_graph_projection_edges",
            "network_graph_projection_nodes",
            "network_graph_projections",
            "entity_relationships",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE tenant_id = :tenant"), {"tenant": w.tenant}
            )


def _as(user: uuid.UUID) -> AccessPrincipal:
    return AccessPrincipal("user", str(user))


def _scalar(engine: Engine, w: ProjectReadWorld, user: uuid.UUID, sql: str, **params: object):
    with Session(engine) as session, tenant_scope(w.tenant), principal_scope(_as(user)):
        try:
            return session.execute(text(sql), params).scalar_one()
        finally:
            session.rollback()


def test_a_projection_edge_stamp_cannot_be_cleared(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, linked: Linked
) -> None:
    """M1: the stamps follow the relationship on any update that names them."""

    edges = "SELECT id FROM network_graph_projection_edges"
    assert linked.projection_edge not in rows_seen(
        engine, _as(world.group_member), world.tenant, edges
    )
    with Session(engine) as session, tenant_scope(world.tenant):
        with principal_scope(_as(world.tenant_role_holder)):
            session.execute(
                text(
                    "UPDATE network_graph_projection_edges SET from_entity_project_id = NULL, "
                    "to_entity_project_id = NULL WHERE id = :id"
                ),
                {"id": linked.projection_edge},
            )
            session.commit()
    with owner_engine.connect() as connection:
        stamps = connection.execute(
            text(
                "SELECT from_entity_project_id, to_entity_project_id "
                "FROM network_graph_projection_edges WHERE id = :id"
            ),
            {"id": linked.projection_edge},
        ).one()
    assert tuple(stamps) == (None, world.project_a)
    assert linked.projection_edge not in rows_seen(
        engine, _as(world.group_member), world.tenant, edges
    )


def test_a_projection_node_of_another_project_is_stamped_by_the_database(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, linked: Linked
) -> None:
    """M2: a node written without its owning project still carries it."""

    foreign_node, own_node = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        for node, entity, claimed in (
            (foreign_node, linked.a_entity, None),
            (own_node, linked.b_entity, world.project_a),
        ):
            connection.execute(
                text(
                    "INSERT INTO network_graph_projection_nodes (id, tenant_id, projection_id, "
                    "entity_id, entity_project_id, x, y, lod_rank) VALUES "
                    "(:id, :tenant, :projection, :entity, :claimed, 0, 0, 1)"
                ),
                {
                    "id": node,
                    "tenant": world.tenant,
                    "projection": linked.projection,
                    "entity": entity,
                    "claimed": claimed,
                },
            )
    nodes = "SELECT id FROM network_graph_projection_nodes"
    narrow = rows_seen(engine, _as(world.group_member), world.tenant, nodes)
    assert own_node in narrow
    assert foreign_node not in narrow
    assert foreign_node in rows_seen(engine, _as(world.tenant_role_holder), world.tenant, nodes)

    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE network_graph_projection_nodes SET entity_project_id = NULL WHERE id = :id"
            ),
            {"id": foreign_node},
        )
        stamps = dict(
            connection.execute(
                text(
                    "SELECT id, entity_project_id FROM network_graph_projection_nodes "
                    "WHERE id IN (:a, :b)"
                ),
                {"a": foreign_node, "b": own_node},
            ).all()
        )
    assert stamps == {foreign_node: world.project_a, own_node: None}
    assert foreign_node not in rows_seen(engine, _as(world.group_member), world.tenant, nodes)


def _contribution(connection, w: ProjectReadWorld, source: uuid.UUID, target: uuid.UUID):
    contribution = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO ontology_relationship_contributions (id, project_id, tenant_id, "
            "source_asset_kind, source_asset_id, contribution_key, relationship_type, "
            "from_entity_id, to_entity_id, created_at, updated_at) VALUES (:id, :project, "
            ":tenant, 'document', gen_random_uuid(), :key, 'reaches', :source, :target, "
            "now(), now())"
        ),
        {
            "id": contribution,
            "project": w.project_b,
            "tenant": w.tenant,
            "key": str(contribution),
            "source": source,
            "target": target,
        },
    )
    return contribution


def test_a_child_row_naming_another_projects_entity_lists_its_project(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    """M3: a project without cross-project edges still hides a child row's foreign endpoint."""

    w = world
    try:
        with owner_engine.begin() as connection:
            a_entity = _entity(connection, w.project_a, w.tenant)
            b_one = _entity(connection, w.project_b, w.tenant)
            b_two = _entity(connection, w.project_b, w.tenant)
            inside = _contribution(connection, w, b_one, b_two)
            listed = connection.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.cross_project_link_projects "
                    "WHERE project_id = :project"
                ),
                {"project": w.project_b},
            )
            assert listed == 0
            reaching = _contribution(connection, w, b_one, a_entity)
            assert connection.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.cross_project_link_projects "
                    "WHERE project_id = :project"
                ),
                {"project": w.project_b},
            )
        rows = "SELECT id FROM ontology_relationship_contributions"
        narrow = rows_seen(engine, _as(w.group_member), w.tenant, rows)
        assert inside in narrow
        assert reaching not in narrow
        assert reaching in rows_seen(engine, _as(w.tenant_role_holder), w.tenant, rows)
    finally:
        _clean(owner_engine, w)


def test_the_child_definers_answer_only_for_a_readable_project(
    engine: Engine, world: ProjectReadWorld, linked: Linked
) -> None:
    """L4: neither child definer tells a caller which entities a project holds."""

    known = (
        "SELECT lodge_relationship_child_known(:project, NULL, ARRAY[CAST(:entity AS uuid)], "
        "(SELECT lodge_entity_read_inputs()))"
    )
    assert (
        _scalar(
            engine, world, world.stranger, known, project=world.project_a, entity=linked.a_entity
        )
        is False
    )
    assert (
        _scalar(
            engine,
            world,
            world.tenant_role_holder,
            known,
            project=world.project_a,
            entity=linked.a_entity,
        )
        is True
    )
    reach = (
        "SELECT lodge_relationship_child_reach(:project, :relationship, CAST(ARRAY[] AS uuid[]))"
    )
    assert (
        _scalar(
            engine,
            world,
            world.stranger,
            reach,
            project=world.project_b,
            relationship=linked.b_to_a,
        )
        is None
    )
    # A readable project does not reach into the relationships of another project.
    assert (
        _scalar(
            engine,
            world,
            world.tenant_role_holder,
            reach,
            project=world.project_a,
            relationship=linked.b_to_a,
        )
        == []
    )
    assert _scalar(
        engine,
        world,
        world.tenant_role_holder,
        reach,
        project=world.project_b,
        relationship=linked.b_to_a,
    ) == [linked.a_entity]


def test_the_link_probes_answer_only_for_a_readable_project(
    engine: Engine, world: ProjectReadWorld, linked: Linked
) -> None:
    """L5: a member of the tenant who cannot read the project learns nothing about its links."""

    probe = "SELECT lodge_project_has_cross_project_links(:project)"
    digest = "SELECT lodge_network_graph_foreign_digest(:project, :owner)"
    assert _scalar(engine, world, world.stranger, probe, project=world.project_b) is False
    assert _scalar(engine, world, world.group_member, probe, project=world.project_b) is True
    assert (
        _scalar(
            engine, world, world.stranger, digest, project=world.project_b, owner=world.project_a
        )
        is None
    )
    assert (
        _scalar(
            engine,
            world,
            world.group_member,
            digest,
            project=world.project_b,
            owner=world.project_a,
        )
        is not None
    )
