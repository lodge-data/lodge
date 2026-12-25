"""Change-aware network projection refresh tests."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import text

import backend.core.network.projections.materialization as projection_materialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph


def test_changed_component_does_not_rewrite_disconnected_nodes(db_session, project) -> None:
    """A changed relationship scopes staging and writes to its component."""

    ada, lab, relationship = _seed_graph(db_session, project)
    unrelated_a = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Unrelated A",
    )
    unrelated_b = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Unrelated B",
    )
    db_session.add_all([unrelated_a, unrelated_b])
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=unrelated_a.id,
            to_entity_id=unrelated_b.id,
            relationship_type="unrelated",
            properties={},
        )
    )
    db_session.commit()
    first = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    unrelated_before = db_session.execute(
        text(
            "SELECT entity_id, updated_at FROM network_graph_projection_nodes "
            "WHERE projection_id = :pid AND entity_id IN (:a, :b) ORDER BY entity_id"
        ),
        {"pid": first.id, "a": unrelated_a.id, "b": unrelated_b.id},
    ).all()

    relationship.relationship_type = "changed"
    db_session.add(relationship)
    db_session.commit()
    second = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    unrelated_after = db_session.execute(
        text(
            "SELECT entity_id, updated_at FROM network_graph_projection_nodes "
            "WHERE projection_id = :pid AND entity_id IN (:a, :b) ORDER BY entity_id"
        ),
        {"pid": second.id, "a": unrelated_a.id, "b": unrelated_b.id},
    ).all()
    assert unrelated_after == unrelated_before
    assert (
        db_session.execute(
            text(
                "SELECT relationship_type FROM network_graph_projection_edges "
                "WHERE projection_id = :pid AND relationship_id = :rid"
            ),
            {"pid": second.id, "rid": relationship.id},
        ).scalar_one()
        == "changed"
    )


def test_stable_rank_contract_keeps_unrelated_labels(db_session, project) -> None:
    """Ranks and groups are row-local, not renumbered by another component."""

    _ada, _lab, relationship = _seed_graph(db_session, project)
    unrelated = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="supplier",
        canonical_name="Unrelated",
    )
    db_session.add(unrelated)
    db_session.commit()
    first = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    before = db_session.execute(
        text(
            "SELECT community, lod_rank FROM network_graph_projection_nodes "
            "WHERE projection_id = :pid AND entity_id = :entity_id"
        ),
        {"pid": first.id, "entity_id": unrelated.id},
    ).one()
    relationship.relationship_type = "changed"
    db_session.add(relationship)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    after = db_session.execute(
        text(
            "SELECT community, lod_rank FROM network_graph_projection_nodes "
            "WHERE projection_id = :pid AND entity_id = :entity_id"
        ),
        {"pid": first.id, "entity_id": unrelated.id},
    ).one()
    assert after == before


def test_bridge_addition_and_removal_preserve_exact_projection_rows(db_session, project) -> None:
    """Bridge churn expands both components and removes the bridge exactly."""

    ada, lab, _ = _seed_graph(db_session, project)
    other_a = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Other A",
    )
    other_b = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Other B",
    )
    db_session.add_all([other_a, other_b])
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=other_a.id,
            to_entity_id=other_b.id,
            relationship_type="other",
            properties={},
        )
    )
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    bridge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=lab.id,
        to_entity_id=other_a.id,
        relationship_type="bridge",
        properties={},
    )
    db_session.add(bridge)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    assert (
        db_session.execute(
            text(
                "SELECT count(*) FROM network_graph_projection_edges WHERE relationship_id = :rid"
            ),
            {"rid": bridge.id},
        ).scalar_one()
        == 1
    )
    db_session.delete(bridge)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    assert (
        db_session.execute(
            text(
                "SELECT count(*) FROM network_graph_projection_edges WHERE relationship_id = :rid"
            ),
            {"rid": bridge.id},
        ).scalar_one()
        == 0
    )


def test_endpoint_change_and_node_deletion_remove_stale_rows(db_session, project) -> None:
    """Endpoint rewrites and entity deletion do not leave orphaned edges."""

    ada, lab, relationship = _seed_graph(db_session, project)
    replacement = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Replacement",
    )
    db_session.add(replacement)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    relationship.to_entity_id = replacement.id
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    assert (
        db_session.execute(
            text(
                "SELECT to_entity_id FROM network_graph_projection_edges "
                "WHERE relationship_id = :rid"
            ),
            {"rid": relationship.id},
        ).scalar_one()
        == replacement.id
    )
    db_session.delete(relationship)
    db_session.commit()
    db_session.delete(replacement)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    assert (
        db_session.execute(
            text("SELECT count(*) FROM network_graph_projection_nodes WHERE entity_id = :eid"),
            {"eid": replacement.id},
        ).scalar_one()
        == 0
    )


def test_rewriting_both_endpoints_removes_the_old_disconnected_edge(db_session, project) -> None:
    """The old component is affected even when neither old endpoint remains."""

    ada, lab, relationship = _seed_graph(db_session, project)
    other_a = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Other A",
    )
    other_b = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Other B",
    )
    db_session.add_all([other_a, other_b])
    db_session.commit()
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    relationship.from_entity_id = other_a.id
    relationship.to_entity_id = other_b.id
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    edge = db_session.execute(
        text(
            "SELECT from_entity_id, to_entity_id "
            "FROM network_graph_projection_edges "
            "WHERE projection_id = :pid AND relationship_id = :rid"
        ),
        {"pid": projection.id, "rid": relationship.id},
    ).one()
    assert edge == (other_a.id, other_b.id)
    old_degrees = db_session.execute(
        text(
            "SELECT entity_id, degree FROM network_graph_projection_nodes "
            "WHERE projection_id = :pid AND entity_id IN (:ada, :lab) ORDER BY entity_id"
        ),
        {"pid": projection.id, "ada": ada.id, "lab": lab.id},
    ).all()
    assert {entity_id: degree for entity_id, degree in old_degrees} == {ada.id: 0, lab.id: 0}


def _projection_value_snapshot(session, projection_id):
    nodes = session.execute(
        text(
            "SELECT entity_id, degree, pagerank, betweenness, community, lod_rank, "
            "geo_x, geo_y, geo_z, geo_lod_rank FROM network_graph_projection_nodes "
            "WHERE projection_id = :pid ORDER BY entity_id"
        ),
        {"pid": projection_id},
    ).all()
    edges = session.execute(
        text(
            "SELECT relationship_id, from_entity_id, to_entity_id, relationship_type, "
            "lod_rank, source_community, target_community, intra_community, evidence_class "
            "FROM network_graph_projection_edges WHERE projection_id = :pid "
            "ORDER BY relationship_id"
        ),
        {"pid": projection_id},
    ).all()
    return nodes, edges


def test_incremental_mutation_matrix_matches_clean_rebuild_values(db_session, project) -> None:
    """All persisted semantic fields match a clean rebuild for graph churn."""

    ada, lab, relationship = _seed_graph(db_session, project)
    isolated = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="supplier",
        canonical_name="Isolated",
    )
    db_session.add(isolated)
    db_session.commit()
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    def compare_clean_rebuild() -> None:
        incremental = _projection_value_snapshot(db_session, projection.id)
        projection.layout_algorithm = "legacy-before-stable-contract"
        projection.graph_signature = "legacy-before-stable-contract"
        db_session.add(projection)
        db_session.commit()
        projection_materialization.materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.commit()
        assert _projection_value_snapshot(db_session, projection.id) == incremental

    relationship.relationship_type = "changed"
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    compare_clean_rebuild()

    bridge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=lab.id,
        to_entity_id=isolated.id,
        relationship_type="bridge",
        properties={},
    )
    db_session.add(bridge)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    compare_clean_rebuild()

    db_session.delete(bridge)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    compare_clean_rebuild()
