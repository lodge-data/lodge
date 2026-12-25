"""A project's network projection draws its links' foreign endpoints one hop out."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, col, select

from backend.core.network.projections import (
    materialize_network_graph_projection,
    network_graph_signature,
)
from backend.core.network.projections.access_freshness import _digests
from backend.core.network.projections.sql import core as projection_core
from backend.core.network.projections.sql.foreign import (
    foreign_stage_binds,
    foreign_stage_statement,
)
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import TYPE_NAME, add_entity, build_world
from backend.tests.support.merged_entities import merge_into

pytestmark = pytest.mark.integration


def _link(session: Session, world, target: Entity | None = None) -> None:
    create_relationship(
        session,
        world.home.id,
        world.person.id,
        (target or world.team).id,
        TYPE_NAME,
        projection_envelope=projection_envelope(session, world.home),
    )
    session.commit()


def _build(session: Session, world):
    projection = materialize_network_graph_projection(
        session,
        project_id=world.home.id,
        tenant_id=world.home.tenant_id,
        prewarm_binary_artifacts=False,
    )
    session.commit()
    nodes = {
        node.entity_id: node.entity_project_id
        for node in session.exec(
            select(NetworkGraphProjectionNode).where(
                col(NetworkGraphProjectionNode.projection_id) == projection.id
            )
        )
    }
    edges = list(
        session.exec(
            select(NetworkGraphProjectionEdge).where(
                col(NetworkGraphProjectionEdge.projection_id) == projection.id
            )
        )
    )
    return projection, nodes, edges


def test_the_projection_includes_the_foreign_endpoint_marked_with_its_project(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)

    _, nodes, edges = _build(db_session, world)

    assert nodes == {world.person.id: None, world.team.id: world.owner.id}
    assert [(e.from_entity_id, e.to_entity_id, e.to_entity_project_id) for e in edges] == [
        (world.person.id, world.team.id, world.owner.id)
    ]


def test_the_projection_stops_one_hop_out(db_session: Session, project, admin_user) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    other_team = add_entity(db_session, world.owner, "Owls", "team")
    # An edge inside the owning project is that project's graph, not this one's.
    db_session.execute(
        text(
            "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
            "to_entity_id, relationship_type, properties, created_at, updated_at) VALUES "
            "(gen_random_uuid(), :project, :tenant, :a, :b, 'rivals', '{}', now(), now())"
        ),
        {
            "project": world.owner.id,
            "tenant": world.owner.tenant_id,
            "a": world.team.id,
            "b": other_team.id,
        },
    )
    db_session.commit()

    _, nodes, _ = _build(db_session, world)

    assert other_team.id not in nodes


def test_a_merge_in_the_owning_project_changes_the_node_on_the_next_build(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    survivor = add_entity(db_session, world.owner, "Hawks (main)", "team")
    _link(db_session, world)
    projection, nodes, _ = _build(db_session, world)
    assert world.team.id in nodes

    revision = merge_into(db_session, world.owner, survivor, world.team)
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()
    _, rebuilt, edges = _build(db_session, world)

    assert rebuilt == {world.person.id: None, survivor.id: world.owner.id}
    assert [e.to_entity_id for e in edges] == [survivor.id]


def test_a_change_in_the_owning_project_marks_the_projection_stale(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    projection, _, _ = _build(db_session, world)
    signature = network_graph_signature(
        db_session, project_id=world.home.id, tenant_id=world.home.tenant_id
    )
    assert projection.graph_signature == signature

    add_entity(db_session, world.owner, "Owls", "team")
    db_session.commit()

    assert (
        network_graph_signature(
            db_session, project_id=world.home.id, tenant_id=world.home.tenant_id
        )
        != signature
    )


def test_a_project_without_links_keeps_its_signature(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    # The owner declares no type of its own, so nothing of another project enters its digest.
    before = network_graph_signature(
        db_session, project_id=world.owner.id, tenant_id=world.owner.tenant_id
    )
    add_entity(db_session, world.home, "Someone", "person")
    db_session.commit()

    assert (
        network_graph_signature(
            db_session, project_id=world.owner.id, tenant_id=world.owner.tenant_id
        )
        == before
    )


def test_projection_keeps_links_and_foreign_freshness_after_type_removal(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    db_session.execute(
        text(
            "DELETE FROM relationship_type_definitions WHERE project_id = :project AND name = :name"
        ),
        {"project": world.home.id, "name": TYPE_NAME},
    )
    db_session.commit()

    projection, nodes, edges = _build(db_session, world)
    assert nodes[world.team.id] == world.owner.id
    assert [edge.to_entity_id for edge in edges] == [world.team.id]
    signature = projection.graph_signature
    add_entity(db_session, world.owner, "Owls", "team")
    db_session.commit()
    assert (
        network_graph_signature(
            db_session, project_id=world.home.id, tenant_id=world.home.tenant_id
        )
        != signature
    )


def _mode(projection) -> str:
    return projection.metadata_json["row_refresh_selection"]["mode"]


def test_an_owner_merge_reaches_the_projection_by_an_incremental_refresh(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    survivor = add_entity(db_session, world.owner, "Hawks (main)", "team")
    _link(db_session, world)
    _build(db_session, world)

    revision = merge_into(db_session, world.owner, survivor, world.team)
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()
    projection, nodes, edges = _build(db_session, world)

    assert _mode(projection) == "incremental"
    assert nodes == {world.person.id: None, survivor.id: world.owner.id}
    assert [e.to_entity_id for e in edges] == [survivor.id]


def test_an_owner_archive_reaches_the_projection_by_an_incremental_refresh(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    _build(db_session, world)

    db_session.execute(
        text("UPDATE entities SET archived_at = now() WHERE id = :id"), {"id": world.team.id}
    )
    db_session.commit()
    projection, nodes, edges = _build(db_session, world)

    assert _mode(projection) == "incremental"
    assert nodes == {world.person.id: None}
    assert edges == []


def _candidate_rows(plan: dict[str, Any]) -> int | None:
    if plan.get("Subplan Name") == "CTE candidate":
        return int(plan["Actual Rows"])
    for child in plan.get("Plans", []):
        rows = _candidate_rows(child)
        if rows is not None:
            return rows
    return None


def test_foreign_staging_looks_up_only_endpoints_outside_the_project(
    db_session: Session, project, admin_user, monkeypatch
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    for name in ("Ana", "Ben", "Cal", "Dee"):
        person = add_entity(db_session, world.home, name, "person")
        _link(db_session, replace(world, person=person))
    staged = projection_core.stage_foreign_entities
    candidates: list[int | None] = []

    def explain_then_stage(session: Session, params: dict[str, object], scope) -> None:
        raw = session.execute(
            foreign_stage_statement("EXPLAIN (ANALYZE, FORMAT JSON)"),
            foreign_stage_binds(params, scope),
        ).scalar_one()
        plan = (json.loads(raw) if isinstance(raw, str) else raw)[0]["Plan"]
        candidates.append(_candidate_rows(plan))
        staged(session, params, scope)

    monkeypatch.setattr(projection_core, "stage_foreign_entities", explain_then_stage)
    _, nodes, edges = _build(db_session, world)

    # Five people link to one team: six endpoints, one of them outside the project.
    assert len(edges) == 5
    assert nodes[world.team.id] == world.owner.id
    assert candidates == [1]


def _signature(session: Session, project) -> str:
    return network_graph_signature(session, project_id=project.id, tenant_id=project.tenant_id)


def test_an_owner_change_the_projection_does_not_read_keeps_the_signature(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    rival = add_entity(db_session, world.owner, "Owls", "team")
    _link(db_session, world)
    before = _signature(db_session, world.home)

    # An edge inside the owner is the owner's graph: this projection never draws it.
    db_session.execute(
        text(
            "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
            "to_entity_id, relationship_type, properties, created_at, updated_at) VALUES "
            "(gen_random_uuid(), :project, :tenant, :a, :b, 'rivals', '{}', now(), now())"
        ),
        {
            "project": world.owner.id,
            "tenant": world.owner.tenant_id,
            "a": world.team.id,
            "b": rival.id,
        },
    )
    db_session.commit()

    assert _signature(db_session, world.home) == before


def test_a_project_without_links_never_digests_another_project(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    owner = world.owner
    reads: list[str] = []

    def _record(_conn, _cursor, statement, *_args) -> None:
        if "lodge_network_graph_" in statement or "relationship_type_definitions" in statement:
            reads.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", _record)
    try:
        _signature(db_session, owner)
        _signature(db_session, world.home)
    finally:
        event.remove(bind, "before_cursor_execute", _record)

    # Each signature finds its foreign owners in its digest statement: one round trip.
    assert len(reads) == 2
    # The owner links nowhere; the home declares a type into the owner.
    assert _digests(db_session, owner.id, None, "graph")[1] == ()
    (foreign,) = _digests(db_session, world.home.id, None, "graph")[1]
    assert foreign.startswith(f"foreign:{owner.id}:")
