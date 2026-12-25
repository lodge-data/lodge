"""The three published projection totals, over the records one caller may count.

Six surfaces publish ``total_entities`` / ``total_relationships`` /
``communities_detected``. The projection row counts everything, so each total is
taken over the rows row-level security returns to the caller, without the
records whose requirements refuse ``aggregate`` (and ``embed`` in public).
Restrictions are configured through the canonical access helpers only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.gated_counts import gated_projection_counts
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions.data_access.record_admission import UngovernedSession
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.flush()
    return entity


def _edge(
    session: Session, project: Project, source: Entity, target: Entity, kind: str
) -> EntityRelationship:
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=kind,
        properties={},
    )
    session.add(edge)
    session.flush()
    return edge


def _projection(
    session: Session,
    project: Project,
    *,
    nodes: list[tuple[Entity, int]],
    edges: list[EntityRelationship],
) -> NetworkGraphProjection:
    """A projection whose stored totals match the rows, as the pipeline's would."""
    row = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        node_count=len(nodes),
        edge_count=len(edges),
        community_count=len({community for _, community in nodes}),
        graph_signature="counts-signature",
        layout_algorithm="forceatlas2",
    )
    session.add(row)
    session.flush()
    for index, (entity, community) in enumerate(nodes):
        session.add(
            NetworkGraphProjectionNode(
                projection_id=row.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                x=float(index),
                y=0.0,
                degree=1,
                community=community,
                pagerank=0.1,
                betweenness=0.0,
                lod_rank=index,
            )
        )
    for index, edge in enumerate(edges):
        session.add(
            NetworkGraphProjectionEdge(
                projection_id=row.id,
                tenant_id=project.tenant_id,
                relationship_id=edge.id,
                from_entity_id=edge.from_entity_id,
                to_entity_id=edge.to_entity_id,
                relationship_type=edge.relationship_type,
                lod_rank=index,
            )
        )
    session.flush()
    return row


@contextmanager
def _as(project: Project, user: User) -> Iterator[None]:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(user.id), viewer_project_id=project.id)),
    ):
        yield


def test_totals_exclude_records_the_caller_cannot_read(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_a = _entity(db_session, project, "Counts Open A")
    open_b = _entity(db_session, project, "Counts Open B")
    hidden = _entity(db_session, project, "Counts Hidden")
    open_edge = _edge(db_session, project, open_a, open_b, "knows")
    hidden_edge = _edge(db_session, project, open_a, open_b, "controls")
    incident_edge = _edge(db_session, project, open_a, hidden, "visits")
    projection = _projection(
        db_session,
        project,
        nodes=[(open_a, 0), (open_b, 0), (hidden, 1)],
        edges=[open_edge, hidden_edge, incident_edge],
    )
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, hidden.id, "secret")
    restrict_record(db_session, defined, "entity_relationships", hidden_edge.id, "secret")

    with _as(project, normal_user):
        unentitled = gated_projection_counts(db_session, projection)
    assert (unentitled.entities, unentitled.relationships, unentitled.communities) == (2, 1, 1)
    assert unentitled.denied_entity_ids == frozenset(), "an unreadable record is never named"

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "secret")
    with _as(project, normal_user):
        entitled = gated_projection_counts(db_session, projection)
    assert (entitled.entities, entitled.relationships, entitled.communities) == (3, 3, 1)


def test_an_aggregate_only_restriction_leaves_the_counts_but_not_the_read(
    db_session: Session, project: Project, normal_user: User
) -> None:
    counted = _entity(db_session, project, "Aggregate Counted")
    uncounted = _entity(db_session, project, "Aggregate Uncounted")
    edge = _edge(db_session, project, counted, uncounted, "knows")
    projection = _projection(
        db_session, project, nodes=[(counted, 0), (uncounted, 1)], edges=[edge]
    )
    defined = define_dimension(db_session, project, "benchmark", ["analyst"])
    restrict_operation(db_session, defined, "entity", uncounted.id, "aggregate", "analyst")

    with _as(project, normal_user):
        counts = gated_projection_counts(db_session, projection)
        still_readable = db_session.get(Entity, uncounted.id)
    assert still_readable is not None, "an aggregate-only rule must not hide the record"
    assert (counts.entities, counts.relationships, counts.communities) == (1, 0, 1)
    assert counts.denied_entity_ids == frozenset({uncounted.id})

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "analyst")
    with _as(project, normal_user):
        counts = gated_projection_counts(db_session, projection)
    assert (counts.entities, counts.relationships, counts.communities) == (2, 1, 1)


def test_public_totals_leave_out_embed_restricted_records(
    db_session: Session, project: Project, normal_user: User
) -> None:
    released = _entity(db_session, project, "Released")
    internal = _entity(db_session, project, "Internal only")
    projection = _projection(db_session, project, nodes=[(released, 0), (internal, 0)], edges=[])
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", internal.id, "embed", "public")

    with _as(project, normal_user):
        assert gated_projection_counts(db_session, projection).entities == 2
        with public_disclosure():
            assert gated_projection_counts(db_session, projection).entities == 1


def test_an_empty_visible_population_counts_zero_not_the_project(
    db_session: Session, project: Project, normal_user: User
) -> None:
    only = _entity(db_session, project, "Only member")
    projection = _projection(db_session, project, nodes=[(only, 0)], edges=[])
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, only.id, "secret")

    with _as(project, normal_user):
        counts = gated_projection_counts(db_session, projection)
    assert (counts.entities, counts.relationships, counts.communities) == (0, 0, 0)


def test_a_project_without_access_tuples_reports_the_stored_totals(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_a = _entity(db_session, project, "Plain A")
    open_b = _entity(db_session, project, "Plain B")
    projection = _projection(db_session, project, nodes=[(open_a, 0), (open_b, 1)], edges=[])

    with _as(project, normal_user):
        counts = gated_projection_counts(db_session, projection)
    assert (counts.entities, counts.relationships, counts.communities) == (2, 0, 2)
    assert counts.denied_entity_ids == frozenset()
    assert counts.denied_relationship_ids == frozenset()


def test_restricted_projects_refuse_an_ungoverned_connection(
    db_session: Session, project: Project, normal_user: User
) -> None:
    hidden = _entity(db_session, project, "Ungoverned Hidden")
    projection = _projection(db_session, project, nodes=[(hidden, 0)], edges=[])
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, hidden.id, "secret")

    with _as(project, normal_user), owner_role(db_session):
        with pytest.raises(UngovernedSession):
            gated_projection_counts(db_session, projection)


def test_a_missing_projection_reports_zero_rather_than_raising(db_session: Session) -> None:
    counts = gated_projection_counts(db_session, None)
    assert (counts.entities, counts.relationships, counts.communities) == (0, 0, 0)
