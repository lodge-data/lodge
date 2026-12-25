"""The link fast path decides exactly as the entity read policies do.

``lodge_link_endpoints_known`` decides a cross-project edge from a primary-key lookup
of its foreign endpoint. These reads are bare statements issued as the runtime role,
so each assertion is the database policy: an endpoint that its record access hides
hides the edge and the edge's child rows until the reader holds the key, and an entity
with no tenant, which the fast path leaves undecided, is decided through row security.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_project_read_access import _define_scope, _grant
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    add_project,
    project_read_world,
    rows_seen,
)

pytestmark = pytest.mark.integration

EDGES = "SELECT id FROM entity_relationships"
CONTRIBUTIONS = "SELECT id FROM ontology_relationship_contributions"
_PROPAGATION = "lodge_propagate_record_access"
_HIDDEN = 3


@dataclass
class Links:
    open_edge: uuid.UUID
    hidden_edges: list[uuid.UUID]
    hidden_children: list[uuid.UUID]
    open_child: uuid.UUID
    key: uuid.UUID


def _entity(connection: Connection, project: uuid.UUID, tenant: uuid.UUID | None) -> uuid.UUID:
    entity = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
            "created_at, updated_at) VALUES (:id, :project, :tenant, 'thing', :name, now(), now())"
        ),
        {"id": entity, "project": project, "tenant": tenant, "name": f"E {entity}"},
    )
    return entity


def _edge(connection: Connection, project, tenant, source, target) -> uuid.UUID:
    edge = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
            "to_entity_id, relationship_type, properties, created_at, updated_at) VALUES "
            "(:id, :project, :tenant, :source, :target, 'reaches', '{}', now(), now())"
        ),
        {"id": edge, "project": project, "tenant": tenant, "source": source, "target": target},
    )
    return edge


def _child(connection: Connection, project, tenant, edge, source, target) -> uuid.UUID:
    child = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO ontology_relationship_contributions (id, project_id, tenant_id, "
            "source_asset_kind, source_asset_id, contribution_key, relationship_type, "
            "from_entity_id, to_entity_id, relationship_id, status, created_at, updated_at) "
            "VALUES (:id, :project, :tenant, 'datatable', gen_random_uuid(), :key, 'reaches', "
            ":source, :target, :edge, 'active', now(), now())"
        ),
        {
            "id": child,
            "project": project,
            "tenant": tenant,
            "key": str(child),
            "source": source,
            "target": target,
            "edge": edge,
        },
    )
    return child


def _restrict(owner_engine: Engine, w: ProjectReadWorld, entities: list[uuid.UUID]) -> uuid.UUID:
    """Restrict the owner's entities after the links exist, holding off write-time propagation.

    The edges keep the access tuple they were written with, so only the read-time
    endpoint check can hide them.
    """

    dimension, keys = _define_scope(owner_engine, w, "restricted")
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(
            session,
            w.project_a,
            AccessRequirements(
                frozenset({ScopeRequirement(dimension, frozenset({keys["restricted"]}))})
            ),
        )
        session.execute(text(f"ALTER TABLE entities DISABLE TRIGGER {_PROPAGATION}"))
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = ANY(:ids)"),
            {"tuple": tuple_id, "ids": entities},
        )
        session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        session.execute(text(f"ALTER TABLE entities ENABLE TRIGGER {_PROPAGATION}"))
        session.commit()
    return keys["restricted"]


def _delete_links(owner_engine: Engine, projects: list[uuid.UUID]) -> None:
    with owner_engine.begin() as connection:
        for table in ("ontology_relationship_contributions", "entity_relationships"):
            connection.execute(
                text(f"DELETE FROM {table} WHERE project_id = ANY(:projects)"),
                {"projects": projects},
            )


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


@pytest.fixture
def links(owner_engine: Engine, world: ProjectReadWorld) -> Iterator[Links]:
    """Project B links to project A, where some targets are restricted by record access."""

    w = world
    with owner_engine.begin() as connection:
        source = _entity(connection, w.project_b, w.tenant)
        open_target = _entity(connection, w.project_a, w.tenant)
        hidden_targets = [_entity(connection, w.project_a, w.tenant) for _ in range(_HIDDEN)]
        open_edge = _edge(connection, w.project_b, w.tenant, source, open_target)
        hidden_edges = [
            _edge(connection, w.project_b, w.tenant, source, target) for target in hidden_targets
        ]
        hidden_children = [
            _child(connection, w.project_b, w.tenant, edge, source, target)
            for edge, target in zip(hidden_edges, hidden_targets, strict=True)
        ]
        open_child = _child(connection, w.project_b, w.tenant, open_edge, source, open_target)
    key = _restrict(owner_engine, w, hidden_targets)
    yield Links(open_edge, hidden_edges, hidden_children, open_child, key)
    _delete_links(owner_engine, w.projects)


def _as(user: uuid.UUID) -> AccessPrincipal:
    return AccessPrincipal("user", str(user))


def test_a_restricted_foreign_endpoint_hides_the_link_until_the_reader_holds_its_key(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    w, reader = world, _as(world.tenant_role_holder)
    edges = rows_seen(engine, reader, w.tenant, EDGES)
    assert links.open_edge in edges
    assert not edges & set(links.hidden_edges)
    _grant(owner_engine, w, w.tenant_role_holder, links.key)
    assert set(links.hidden_edges) <= rows_seen(engine, reader, w.tenant, EDGES)
    # The key opens nothing to a reader of only the linking project.
    _grant(owner_engine, w, w.group_member, links.key)
    assert not rows_seen(engine, _as(w.group_member), w.tenant, EDGES) & set(links.hidden_edges)


def test_child_rows_of_a_hidden_link_are_hidden_with_it(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    w, reader = world, _as(world.tenant_role_holder)
    children = rows_seen(engine, reader, w.tenant, CONTRIBUTIONS)
    assert links.open_child in children
    assert not children & set(links.hidden_children)
    _grant(owner_engine, w, w.tenant_role_holder, links.key)
    assert set(links.hidden_children) <= rows_seen(engine, reader, w.tenant, CONTRIBUTIONS)


def test_an_endpoint_without_a_tenant_is_decided_through_row_security(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    linking = uuid.uuid4()
    with owner_engine.begin() as connection:
        add_project(connection, linking, None, w.owner)
        source = _entity(connection, linking, None)
        target = _entity(connection, w.legacy, None)
        # The write guards refuse a new cross-project link without a tenant, so the
        # row is placed as it would stand from before them, stamp included.
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        edge = _edge(connection, linking, None, source, target)
        connection.execute(
            text("UPDATE entity_relationships SET to_entity_project_id = :owner WHERE id = :id"),
            {"owner": w.legacy, "id": edge},
        )
    try:
        with Session(engine) as session, tenant_scope(w.tenant), principal_scope(_as(w.owner)):
            undecided = session.execute(
                text(
                    "SELECT public.lodge_link_endpoints_known(:project, :entity, NULL, NULL, "
                    "false, public.lodge_entity_read_inputs())"
                ),
                {"project": w.legacy, "entity": target},
            ).scalar_one()
            session.rollback()
        assert undecided is None
        assert edge in rows_seen(engine, _as(w.owner), w.tenant, EDGES)
        assert edge not in rows_seen(engine, _as(w.stranger), w.tenant, EDGES)
    finally:
        _delete_links(owner_engine, [linking])
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM entities WHERE project_id = :project"), {"project": linking}
            )
