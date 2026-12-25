"""A relationship window over a revision that fell back to the delta walk.

An active revision loses its completion certificate whenever a writer touches
its membership deltas outside activation, and reads then walk the deltas. The
window reads each edge's endpoint identity from that walk: probed once per edge
and per lookup, it rescans the walk's whole output every time, which measured
9.8 s for one hub's card (30,921 edges against 4,000 memberships). The window
now builds the walk once per statement and reads identities from it as a keyed
map. These tests pin both halves: the answer is exactly the certified one, and
the plan never rescans the effective set per edge.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    effective_memberships_certified,
    persist_effective_memberships,
)
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

MENTIONS = 30
MERGED = 20
CANONICALS = 10


def _entity(session: Session, project: Project, entity_type: str, name: str) -> Entity:
    row = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(row)
    session.flush()
    return row


def _edge(session: Session, project: Project, source: Entity, target: Entity) -> None:
    session.add(
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="mentions",
        )
    )


def _merge(
    session: Session, project: Project, revision: EntityGraphRevision, member: Entity, into: Entity
) -> None:
    session.add(
        EntityGraphRevisionMembership(
            project_id=project.id,
            tenant_id=project.tenant_id,
            revision_id=revision.id,
            member_entity_id=member.id,
            canonical_entity_id=into.id,
            membership_status="merged",
        )
    )


def _seed(session: Session, project: Project) -> dict[str, Any]:
    """A hub named by mentions, most of whose sources merge into a few canonicals.

    One source merges into the hub itself, so its edge is a self-loop once
    canonicalized and must not be counted.
    """
    hub = _entity(session, project, "country", "Hub")
    canonicals = [_entity(session, project, "news_item", f"Story {i}") for i in range(CANONICALS)]
    mentions = [_entity(session, project, "news_item", f"Mention {i}") for i in range(MENTIONS)]
    alias_of_hub = _entity(session, project, "country", "Hub (alias)")
    for mention in mentions:
        _edge(session, project, mention, hub)
    _edge(session, project, alias_of_hub, hub)
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={},
    )
    session.add(revision)
    session.flush()
    for index, mention in enumerate(mentions[:MERGED]):
        _merge(session, project, revision, mention, canonicals[index % CANONICALS])
    _merge(session, project, revision, alias_of_hub, hub)
    project.active_entity_graph_revision_id = revision.id
    session.add(project)
    session.commit()
    return {
        "revision": revision,
        "hub": hub,
        "canonicals": canonicals,
        "mentions": mentions,
    }


def _windows(
    session: Session, project: Project, entity_ids: list[uuid.UUID], limit: int | None
) -> dict[uuid.UUID, tuple]:
    windows = canonical_relationship_windows_for_entities(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=entity_ids,
        limit_per_entity=limit,
    )
    return {
        entity_id: (
            window.canonical_entity_id,
            window.total,
            [
                (row.relationship_id, row.canonical_from_entity_id, row.canonical_to_entity_id)
                for row in window.rows
            ],
        )
        for entity_id, window in windows.items()
    }


def _membership_scan_loops(plan: dict) -> list[int]:
    """``Actual Loops`` of every scan of the effective membership CTEs in ``plan``."""

    loops = []
    if plan.get("Node Type") == "CTE Scan" and str(plan.get("CTE Name", "")).startswith(
        "effective_revision_memberships"
    ):
        loops.append(int(plan["Actual Loops"]))
    for child in plan.get("Plans", ()):
        loops.extend(_membership_scan_loops(child))
    return loops


def test_walked_window_is_the_certified_window(db_session: Session, project: Project) -> None:
    seeded = _seed(db_session, project)
    hub = seeded["hub"]
    member = seeded["mentions"][0]
    canonical = seeded["canonicals"][3]
    requested = [hub.id, member.id, canonical.id]
    assert not effective_memberships_certified(db_session, revision_id=seeded["revision"].id)

    walked = {limit: _windows(db_session, project, requested, limit) for limit in (5, None)}

    persist_effective_memberships(db_session, revision=seeded["revision"])
    db_session.commit()
    assert effective_memberships_certified(db_session, revision_id=seeded["revision"].id)
    certified = {limit: _windows(db_session, project, requested, limit) for limit in (5, None)}

    assert walked == certified
    canonical_id, total, rows = walked[None][hub.id]
    # Every mention counts once; the alias merged into the hub is a self-loop.
    assert (canonical_id, total, len(rows)) == (hub.id, MENTIONS, MENTIONS)
    merged_sources = {row[1] for row in rows} & {c.id for c in seeded["canonicals"]}
    assert merged_sources == {c.id for c in seeded["canonicals"]}
    # A merged member reads as its canonical entity, with the canonical's edges.
    assert walked[None][member.id][0] == seeded["canonicals"][0].id
    assert walked[None][member.id][1] == MERGED // CANONICALS
    assert walked[5][hub.id][1] == MENTIONS and len(walked[5][hub.id][2]) == 5


def test_walked_window_never_rescans_the_effective_set_per_edge(
    db_session: Session, project: Project
) -> None:
    seeded = _seed(db_session, project)
    requested = [seeded["hub"].id]
    captured: list[tuple[str, Any]] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        if "requested_canonical" in statement and "effective_revision_memberships" in statement:
            captured.append((statement, parameters))

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", _capture)
    try:
        _windows(db_session, project, requested, 5)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)
    assert len(captured) == 2
    assert sum("eligible_relationships" in statement for statement, _ in captured) == 1
    cursor = db_session.connection().connection.driver_connection.cursor()
    for statement, parameters in captured:
        cursor.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {statement}", parameters)
        loops = _membership_scan_loops(cursor.fetchone()[0][0]["Plan"])

        # Both the proof and the populated window read the walk a bounded
        # number of times per requested entity, never once per candidate edge.
        assert loops, "the walked revision must still be read"
        assert max(loops) <= len(requested), loops
