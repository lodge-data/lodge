"""The full and ranked window branches describe a restricted entity identically.

``max_nodes`` is a query parameter, so the caller picks which branch answers:
``node_count`` or more takes the full-projection fast path, anything less takes
the ranked path. Both read on the caller's governed session, so a reader
without the entity's key gets neither its name, its type, its metrics nor its
place in the type counts, on either branch and in either payload shape. A
public read also leaves out an embed-restricted entity on both branches.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.windows.loader_window import (
    load_projected_graph_window,
)
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration

_SECRET_TYPE = "classified_site"
_SECRET_NAME = "Ranked Classified"


def _seed(session: Session, project: Project) -> tuple[NetworkGraphProjection, Entity]:
    """Three nodes, the restricted one ranked first so no budget ranks it out."""
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Ranked Open {index}",
            properties={},
        )
        for index in range(2)
    ]
    hidden = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=_SECRET_TYPE,
        canonical_name=_SECRET_NAME,
        properties={},
    )
    session.add_all([*entities, hidden])
    session.commit()
    row = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        node_count=3,
        edge_count=2,
        community_count=2,
        graph_signature="ranked-shape",
        layout_algorithm="forceatlas2",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    for index, entity in enumerate([*entities, hidden]):
        session.add(
            NetworkGraphProjectionNode(
                projection_id=row.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                x=float(index),
                y=1.0,
                degree=9 if entity is hidden else 1,
                community=7 if entity is hidden else 0,
                pagerank=0.99 if entity is hidden else 0.01,
                betweenness=0.88 if entity is hidden else 0.0,
                lod_rank=0 if entity is hidden else index + 1,
            )
        )
    for rank, entity in enumerate(entities):
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=hidden.id,
            to_entity_id=entity.id,
            relationship_type="visited",
            properties={},
        )
        session.add(relationship)
        session.flush()
        session.add(
            NetworkGraphProjectionEdge(
                projection_id=row.id,
                tenant_id=project.tenant_id,
                relationship_id=relationship.id,
                from_entity_id=hidden.id,
                to_entity_id=entity.id,
                relationship_type="visited",
                lod_rank=rank,
            )
        )
    session.commit()
    return row, hidden


@contextmanager
def _as(project: Project, user: User) -> Iterator[None]:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(user.id), viewer_project_id=project.id)),
    ):
        yield


def _branches(session: Session, projection: NetworkGraphProjection) -> dict[str, object]:
    return {
        "ranked": load_projected_graph_window(
            session, projection=projection, max_nodes=2, max_edges=10
        ),
        "full": load_projected_graph_window(
            session, projection=projection, max_nodes=750, max_edges=10
        ),
        "full_compact": load_projected_graph_window(
            session, projection=projection, max_nodes=750, max_edges=10, compact=True
        ),
    }


def test_neither_branch_describes_a_restricted_entity(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, hidden = _seed(db_session, project)
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, hidden.id, "secret")

    with _as(project, normal_user):
        windows = _branches(db_session, projection)
    for name, window in windows.items():
        text = repr(window.nodes) + repr(window.type_counts)  # type: ignore[attr-defined]
        assert str(hidden.id) not in text, name
        assert _SECRET_NAME not in text, name
        assert _SECRET_TYPE not in text, name
        assert set(window.type_counts) == {"person"}, name  # type: ignore[attr-defined]
        assert len(window.nodes) == 2, name  # type: ignore[attr-defined]


def test_an_entitled_reader_gets_the_name_type_and_metrics(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, hidden = _seed(db_session, project)
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, hidden.id, "secret")
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "secret")

    with _as(project, normal_user):
        windows = _branches(db_session, projection)
    for name in ("ranked", "full"):
        window = windows[name]
        classified = [node for node in window.nodes if node["id"] == str(hidden.id)]  # type: ignore[attr-defined]
        assert len(classified) == 1, name
        assert classified[0]["label"] == _SECRET_NAME
        assert classified[0]["entity_type"] == _SECRET_TYPE
        # Metrics are recomputed over the graph this reader is admitted to, not
        # copied from the stored projection row.
        assert classified[0]["metrics"]["degree"] == 2
        assert len({node["metrics"]["community"] for node in window.nodes}) == 1  # type: ignore[attr-defined]
        assert _SECRET_TYPE in window.type_counts  # type: ignore[attr-defined]
    compact = windows["full_compact"]
    assert str(hidden.id) in {node[0] for node in compact.nodes}  # type: ignore[attr-defined]


def test_an_embed_restriction_leaves_both_public_branches_only(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, hidden = _seed(db_session, project)
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_operation(db_session, defined, "entity", hidden.id, "embed", "secret")

    with _as(project, normal_user):
        signed_in = _branches(db_session, projection)
        with public_disclosure():
            public = _branches(db_session, projection)
    for name in signed_in:
        assert _SECRET_NAME in repr(signed_in[name].nodes), name  # type: ignore[attr-defined]
        assert str(hidden.id) not in repr(public[name].nodes), name  # type: ignore[attr-defined]
        assert _SECRET_NAME not in repr(public[name].nodes), name  # type: ignore[attr-defined]
        assert _SECRET_TYPE not in repr(public[name].type_counts), name  # type: ignore[attr-defined]
