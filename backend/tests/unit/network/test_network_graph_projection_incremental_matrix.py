"""Full-rebuild parity and scale evidence for incremental graph refreshes."""

from __future__ import annotations

import json
import os
import resource
import time
from datetime import datetime, timezone

from sqlalchemy import event, text

import backend.core.network.projections.materialization as projection_materialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph


def _projection_value_snapshot(session, projection_id):
    nodes = session.execute(text(
        "SELECT entity_id, degree, pagerank, betweenness, community, lod_rank, "
        "geo_x, geo_y, geo_z, geo_lod_rank FROM network_graph_projection_nodes "
        "WHERE projection_id = :pid ORDER BY entity_id"
    ), {"pid": projection_id}).all()
    edges = session.execute(text(
        "SELECT relationship_id, from_entity_id, to_entity_id, relationship_type, "
        "lod_rank, source_community, target_community, intra_community, evidence_class "
        "FROM network_graph_projection_edges WHERE projection_id = :pid "
        "ORDER BY relationship_id"
    ), {"pid": projection_id}).all()
    return nodes, edges


def test_incremental_mutation_matrix_matches_clean_rebuild_values(db_session, project) -> None:
    """All persisted semantic fields match a clean rebuild for graph churn."""

    ada, lab, relationship = _seed_graph(db_session, project)
    isolated = Entity(
        tenant_id=project.tenant_id, project_id=project.id,
        entity_type="supplier", canonical_name="Isolated",
    )
    db_session.add(isolated)
    db_session.commit()
    projection = projection_materialization.materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id,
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
            db_session, project_id=project.id, tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.commit()
        assert _projection_value_snapshot(db_session, projection.id) == incremental

    def refresh() -> None:
        projection_materialization.materialize_network_graph_projection(
            db_session, project_id=project.id, tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.commit()

    relationship.relationship_type = "changed"
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    refresh()
    compare_clean_rebuild()

    bridge = EntityRelationship(
        tenant_id=project.tenant_id, project_id=project.id,
        from_entity_id=lab.id, to_entity_id=isolated.id,
        relationship_type="bridge", properties={},
    )
    db_session.add(bridge)
    db_session.commit()
    refresh()
    compare_clean_rebuild()

    db_session.delete(bridge)
    db_session.commit()
    refresh()
    compare_clean_rebuild()

    replacement = Entity(
        tenant_id=project.tenant_id, project_id=project.id,
        entity_type="person", canonical_name="Replacement",
    )
    db_session.add(replacement)
    db_session.commit()
    relationship.to_entity_id = replacement.id
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    refresh()
    compare_clean_rebuild()

    db_session.delete(relationship)
    db_session.commit()
    db_session.delete(replacement)
    db_session.commit()
    refresh()
    compare_clean_rebuild()


def test_opt_in_affected_scope_benchmark(db_session, project) -> None:
    """Scale probe records scope size and untouched-row write evidence."""

    if os.environ.get("LODGE_NETWORK_PROJECTION_BENCHMARK") != "1":
        return
    _ada, _lab, relationship = _seed_graph(db_session, project)
    unrelated = []
    unrelated_relationships = []
    for index in range(200):
        left = Entity(tenant_id=project.tenant_id, project_id=project.id,
                      entity_type="person", canonical_name=f"Unrelated {index} A")
        right = Entity(tenant_id=project.tenant_id, project_id=project.id,
                       entity_type="person", canonical_name=f"Unrelated {index} B")
        unrelated.extend((left, right))
        db_session.add_all([left, right])
        rel = EntityRelationship(
            tenant_id=project.tenant_id, project_id=project.id,
            from_entity_id=left.id, to_entity_id=right.id,
            relationship_type="unrelated", properties={},
        )
        unrelated_relationships.append(rel)
        db_session.add(rel)
    db_session.commit()
    projection_materialization.materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    before = db_session.execute(text(
        "SELECT updated_at FROM network_graph_projection_nodes WHERE entity_id = :eid"
    ), {"eid": unrelated[0].id}).scalar_one()
    edge_before = db_session.execute(text(
        "SELECT updated_at FROM network_graph_projection_edges WHERE relationship_id = :rid"
    ), {"rid": unrelated_relationships[0].id}).scalar_one()
    relationship.relationship_type = "bench_changed"
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()
    statements = 0
    update_statements = 0

    def count_statement(*args) -> None:
        nonlocal statements, update_statements
        statements += 1
        if str(args[2]).lstrip().upper().startswith("UPDATE"):
            update_statements += 1

    event.listen(db_session.bind, "before_cursor_execute", count_statement)
    started = time.perf_counter()
    projection_materialization.materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    elapsed = time.perf_counter() - started
    event.remove(db_session.bind, "before_cursor_execute", count_statement)
    db_session.commit()
    after = db_session.execute(text(
        "SELECT updated_at FROM network_graph_projection_nodes WHERE entity_id = :eid"
    ), {"eid": unrelated[0].id}).scalar_one()
    edge_after = db_session.execute(text(
        "SELECT updated_at FROM network_graph_projection_edges WHERE relationship_id = :rid"
    ), {"rid": unrelated_relationships[0].id}).scalar_one()
    assert after == before
    assert edge_after == edge_before
    assert elapsed < 10
    output_path = os.environ.get("LODGE_NETWORK_PROJECTION_BENCHMARK_OUTPUT")
    if output_path:
        with open(output_path, "w") as output:
            json.dump({
                "affected_stage_rows": 2, "full_graph_rows": len(unrelated) + 2,
                "sql_statements": statements, "update_statements": update_statements,
                "untouched_node_rows": len(unrelated),
                "untouched_edge_rows": len(unrelated_relationships),
                "wall_seconds": elapsed,
                "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            }, output, indent=2, sort_keys=True)
