"""A hub seed cannot pull its whole neighbourhood into one search (real Postgres)."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.search.agent_search.graph import (
    MAX_EDGES_PER_SEED,
    add_edges_within,
    load_candidate_graph,
)

pytestmark = pytest.mark.unit

ENTITY = AssetKind.ENTITY.value


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        project_id=project.id,
        entity_type="product",
        canonical_name=name,
        aliases=[],
        tenant_id=project.tenant_id,
    )
    db_session.add(entity)
    return entity


def _relate(db_session: Session, project: Project, left: Entity, right: Entity) -> None:
    db_session.add(
        EntityRelationship(
            project_id=project.id,
            from_entity_id=left.id,
            to_entity_id=right.id,
            relationship_type="ordered_with",
            tenant_id=project.tenant_id,
        )
    )


def test_hub_seed_contributes_a_bounded_neighbourhood(
    db_session: Session, project: Project
) -> None:
    hub = _entity(db_session, project, "Road bike")
    lines = [_entity(db_session, project, f"Order line {i}") for i in range(MAX_EDGES_PER_SEED * 3)]
    db_session.flush()
    for line in lines[: MAX_EDGES_PER_SEED * 2]:
        _relate(db_session, project, line, hub)
    for line in lines[MAX_EDGES_PER_SEED * 2 :]:
        _relate(db_session, project, hub, line)
    db_session.commit()

    hub_key = (ENTITY, hub.id)
    graph, neighbours = load_candidate_graph(
        db_session, project.id, {hub_key}, tenant_id=project.tenant_id
    )

    # At most MAX_EDGES_PER_SEED from each direction of the relationship.
    assert len(neighbours) == MAX_EDGES_PER_SEED * 2
    assert set(graph[hub_key]) == neighbours


def test_edges_within_add_only_pairs_inside_the_kept_set(
    db_session: Session, project: Project
) -> None:
    seed = _entity(db_session, project, "Seed")
    kept = _entity(db_session, project, "Kept neighbour")
    other_kept = _entity(db_session, project, "Other kept neighbour")
    dropped = _entity(db_session, project, "Dropped neighbour")
    db_session.flush()
    _relate(db_session, project, seed, kept)
    _relate(db_session, project, seed, other_kept)
    _relate(db_session, project, kept, other_kept)
    _relate(db_session, project, kept, dropped)
    db_session.commit()

    seed_key, kept_key, other_key, dropped_key = (
        (ENTITY, seed.id),
        (ENTITY, kept.id),
        (ENTITY, other_kept.id),
        (ENTITY, dropped.id),
    )
    graph, _ = load_candidate_graph(db_session, project.id, {seed_key}, tenant_id=project.tenant_id)
    keys = {seed_key, kept_key, other_key}
    add_edges_within(db_session, project.id, graph, keys, tenant_id=project.tenant_id)

    assert other_key in graph[kept_key]
    assert dropped_key not in graph.get(kept_key, {})
    assert dropped_key not in graph
