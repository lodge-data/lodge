"""The last check before a traversal response drops what the entity read model refuses."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.ontology.read_models.relationship_traversal import (
    Traversal,
    TraversalPlan,
    TraversedEdge,
    restrict_to_visible,
)
from backend.modules.ontology.read_models.revision_sql import CanonicalRelationshipRow

pytestmark = pytest.mark.unit

A, B, C, D = (uuid.uuid4() for _ in range(4))


def _walk(*pairs: tuple[uuid.UUID, uuid.UUID, int]) -> tuple[Traversal, dict[tuple, uuid.UUID]]:
    ids: dict[tuple, uuid.UUID] = {}
    walk = Traversal(node_depths={A: 0})
    for source, target, depth in pairs:
        ids[(source, target)] = uuid.uuid4()
        walk.edges.append(
            TraversedEdge(
                row=CanonicalRelationshipRow(ids[(source, target)], source, target), depth=depth
            )
        )
        walk.node_depths.setdefault(source, depth - 1)
        walk.node_depths.setdefault(target, depth)
    walk.depth_reached = max(depth for _, _, depth in pairs)
    return walk, ids


def _plan(direction: str = "out") -> TraversalPlan:
    return TraversalPlan(
        start_entity_ids=[A],
        relationship_types=["t"],
        direction=direction,  # type: ignore[arg-type]
        max_depth=8,
        max_edges=100,
    )


def test_a_walk_whose_entities_are_all_visible_is_returned_unchanged() -> None:
    walk, _ = _walk((A, B, 1), (B, C, 2))

    assert restrict_to_visible(walk, _plan(), {A, B, C}) is walk


def test_a_hidden_entity_takes_its_edges_and_everything_reached_only_through_it() -> None:
    walk, ids = _walk((A, B, 1), (B, C, 2), (A, D, 1))

    restricted = restrict_to_visible(walk, _plan(), {A, C, D})

    assert [edge.row.relationship_id for edge in restricted.edges] == [ids[(A, D)]]
    assert set(restricted.node_depths) == {A, D}
    assert restricted.depth_reached == 1


def test_an_entity_reachable_another_way_stays_with_its_new_depth() -> None:
    walk, ids = _walk((A, B, 1), (B, C, 2), (A, D, 1), (D, C, 2))

    restricted = restrict_to_visible(walk, _plan(), {A, C, D})

    assert {edge.row.relationship_id for edge in restricted.edges} == {ids[(A, D)], ids[(D, C)]}
    assert restricted.node_depths == {A: 0, D: 1, C: 2}


def test_the_walk_direction_decides_what_is_still_reachable() -> None:
    walk, ids = _walk((B, A, 1), (C, B, 2))

    inbound = restrict_to_visible(walk, _plan("in"), {A, C})
    outbound = restrict_to_visible(walk, _plan("out"), {A, C})

    assert inbound.edges == [] and set(inbound.node_depths) == {A}
    assert outbound.edges == [] and set(outbound.node_depths) == {A}
    assert ids


def test_the_truncation_reason_survives_restriction() -> None:
    walk, _ = _walk((A, B, 1))
    walk.truncated = "max_edges"

    assert restrict_to_visible(walk, _plan(), {A}).truncated == "max_edges"
