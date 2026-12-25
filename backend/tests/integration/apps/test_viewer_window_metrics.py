"""A small display window retains the full admitted projection's scores."""

import pytest

from backend.core.network.projections import load_projected_graph_window
from backend.core.network.projections.viewer_analysis import analyze_visible_graph
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_viewer_analysis_authority import job as job
from backend.tests.integration.access.test_viewer_analysis_authority import member as member
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = pytest.mark.integration


def test_display_window_preserves_the_full_admitted_metrics(db_session, project, member, job):
    _, projection, first = job
    extra = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="record",
            canonical_name=name,
        )
        for name in ("Outside window", "Hidden record")
    ]
    db_session.add_all(extra)
    db_session.flush()
    identifiers = [*first, *(entity.id for entity in extra)]
    for rank, entity in enumerate(extra, 2):
        db_session.add(
            NetworkGraphProjectionNode(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                x=rank,
                y=0,
                lod_rank=rank,
            )
        )
    edges = []
    for source, target in (
        (identifiers[0], identifiers[1]),
        (identifiers[1], identifiers[2]),
        (identifiers[1], identifiers[3]),
    ):
        edge = EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=source,
            to_entity_id=target,
            relationship_type="linked",
        )
        db_session.add(edge)
        edges.append(edge)
    db_session.flush()
    for rank, edge in enumerate(edges):
        db_session.add(
            NetworkGraphProjectionEdge(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                relationship_id=edge.id,
                from_entity_id=edge.from_entity_id,
                to_entity_id=edge.to_entity_id,
                relationship_type=edge.relationship_type,
                lod_rank=rank,
            )
        )
    projection.node_count, projection.edge_count = 4, 3
    db_session.add(projection)
    db_session.flush()
    keys = define_dimension(db_session, project, "display-window", ["staff"])
    restrict_entity(db_session, keys, identifiers[3], "staff")
    with _as(project, member):
        window = load_projected_graph_window(
            db_session, projection=projection, max_nodes=2, max_edges=100
        )
    assert {node["id"] for node in window.nodes} == {str(value) for value in first}
    expected = analyze_visible_graph(
        identifiers[:3], [(identifiers[0], identifiers[1]), (identifiers[1], identifiers[2])]
    )
    for node in window.nodes:
        assert node["metrics"] == expected.metrics[node["id"]]
    # B has a second admitted connection outside the display window. The hidden
    # third connection contributes to none of its metrics.
    second = next(node for node in window.nodes if node["id"] == str(identifiers[1]))
    assert second["metrics"]["degree"] == 2
    assert len(window.edges) == 1
