"""Projection edge uniqueness regressions."""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections import materialize_network_graph_projection
from backend.models.projects.projects import Project
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph


def test_materialization_emits_one_projection_edge_per_relationship(
    db_session: Session,
    project: Project,
) -> None:
    _seed_graph(db_session, project)

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    duplicate_rows = db_session.execute(
        text(
            """
            SELECT relationship_id, count(*) AS projected_rows
            FROM network_graph_projection_edges
            WHERE projection_id = :projection_id
            GROUP BY relationship_id
            HAVING count(*) > 1
            """
        ),
        {"projection_id": projection.id},
    ).all()
    assert duplicate_rows == []
