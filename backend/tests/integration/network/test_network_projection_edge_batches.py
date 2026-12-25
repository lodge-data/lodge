"""Bounded graph edge writes remain atomic, complete, and cancellation-aware."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.core.network.projections.sql import edges
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import GraphExecutionCancelled
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph

pytestmark = pytest.mark.integration


def test_production_page_bound_writes_complete_final_page(db_session, project):
    """Exercise the production bound without replacing it with a test constant."""
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="page-bound",
        layout_algorithm="page-bound",
    )
    db_session.add(projection)
    db_session.flush()
    projection_id = projection.id
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Hub",
    )
    db_session.add(entity)
    db_session.flush()
    db_session.execute(
        text(
            "INSERT INTO entity_relationships (id, tenant_id, project_id, created_at, updated_at, "
            "from_entity_id, to_entity_id, relationship_type, properties) "
            "SELECT gen_random_uuid(), :tenant, :project, now(), now(), :entity, :entity, "
            "'related', '{}' FROM generate_series(1, 10003)"
        ),
        {"tenant": project.tenant_id, "project": project.id, "entity": entity.id},
    )
    db_session.execute(
        text(
            "CREATE TEMP TABLE network_graph_projection_nodes_stage ON COMMIT DROP AS "
            "SELECT CAST(:entity AS uuid) AS entity_id, 1 AS community"
        ),
        {"entity": entity.id},
    )
    db_session.execute(
        text(
            "CREATE TEMP TABLE network_graph_projection_relationships_stage ON COMMIT DROP AS "
            "SELECT r.id AS relationship_id, r.from_entity_id, r.to_entity_id, "
            "r.relationship_type::text AS relationship_type, 1 AS evidence_class "
            "FROM entity_relationships r WHERE r.project_id = :project"
        ),
        {"project": project.id},
    )
    progress = []

    def record(stage, **values):
        assert stage == "insert_edges"
        progress.append((values["items"], values["total"]))

    assert (
        edges.insert_projection_edges(
            db_session,
            params={"tenant_id": project.tenant_id, "projection_id": projection_id},
            progress_callback=record,
        )
        == 10003
    )
    assert progress == [(0, 10003), (5000, 10003), (10000, 10003), (10003, 10003)]
    actual = _edges(db_session, projection_id)
    expected = set(
        db_session.execute(
            text("SELECT relationship_id FROM network_graph_projection_relationships_stage")
        ).scalars()
    )
    assert len(actual) == 10003
    assert {row.relationship_id for row in actual} == expected


def _refresh(session, project, progress=None):
    return materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
        progress_callback=progress,
    )


def _edges(session, projection_id):
    return session.execute(
        text(
            "SELECT relationship_id,id,from_entity_id,to_entity_id,evidence_class "
            "FROM network_graph_projection_edges WHERE projection_id=:id ORDER BY relationship_id"
        ),
        {"id": projection_id},
    ).all()


@pytest.mark.parametrize("on_branch", [False, True])
def test_multiple_edge_pages_preserve_every_edge_and_reuse_existing_rows(
    db_session,
    project,
    monkeypatch,
    on_branch,
):
    branch_id = None
    if on_branch:
        branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Pages")
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    monkeypatch.setattr(edges, "_EDGE_INSERT_BATCH_SIZE", 2)
    with selected_branch_scope(branch_id):
        source, target, initial = _seed_graph(db_session, project)
        new_edges = [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch_id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type=f"type_{i}",
                properties={"complete_evidence": "evidence " * 1000},
            )
            for i in range(6)
        ]
        db_session.add_all(new_edges)
        db_session.commit()
        expected = {initial.id, *(edge.id for edge in new_edges)}
        progress = []

        def record(stage, **values):
            if stage == "insert_edges":
                progress.append((values["items"], values["total"]))

        projection = _refresh(db_session, project, record)
        before = _edges(db_session, projection.id)
        assert {row.relationship_id for row in before} == expected
        assert len(before) == 7
        assert progress == [(0, 7), (2, 7), (4, 7), (6, 7), (7, 7)]
        assert {row.evidence_class for row in before} == {1}
        projection.graph_signature = "force-full"
        projection.layout_algorithm = "force-full"
        db_session.add(projection)
        db_session.commit()
        progress.clear()
        _refresh(db_session, project, record)
        assert _edges(db_session, projection.id) == before
        assert progress == [(0, 0)]


def test_cancellation_between_pages_rolls_back_graph_and_retry_completes(
    db_session,
    project,
    monkeypatch,
):
    source, target, initial = _seed_graph(db_session, project)
    projection = _refresh(db_session, project)
    db_session.commit()
    projection_id = projection.id
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Hub",
    )
    db_session.add(entity)
    db_session.flush()
    db_session.execute(
        text(
            "INSERT INTO entity_relationships (id, tenant_id, project_id, created_at, updated_at, "
            "from_entity_id, to_entity_id, relationship_type, properties) "
            "SELECT gen_random_uuid(), :tenant, :project, now(), now(), :entity, :entity, "
            "'related', '{}' FROM generate_series(1, 10003)"
        ),
        {"tenant": project.tenant_id, "project": project.id, "entity": entity.id},
    )
    before = _edges(db_session, projection_id)
    # Savepoint-backed test commits retain ON COMMIT DROP tables.
    db_session.execute(text("DROP TABLE network_graph_projection_missing_edges"))
    additions = [
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type=f"new_{i}",
        )
        for i in range(5)
    ]
    db_session.add_all(additions)
    db_session.commit()
    expected = {initial.id, *(edge.id for edge in additions)}
    monkeypatch.setattr(edges, "_EDGE_INSERT_BATCH_SIZE", 2)
    reached = []

    def cancel(stage, **values):
        if stage == "insert_edges" and values["items"] == 2:
            reached.append(values["items"])
            raise GraphExecutionCancelled("Operator cancelled after one edge page")

    with pytest.raises(GraphExecutionCancelled):
        _refresh(db_session, project, cancel)
    db_session.rollback()
    assert reached == [2]
    assert _edges(db_session, projection_id) == before
    assert (
        db_session.execute(
            text("SELECT to_regclass('pg_temp.network_graph_projection_missing_edges')")
        ).scalar_one()
        is None
    )
    _refresh(db_session, project)
    after = _edges(db_session, projection_id)
    assert len(after) == 6
    assert {row.relationship_id for row in after} == expected
    assert (
        next(row.id for row in after if row.relationship_id == before[0].relationship_id)
        == before[0].id
    )
