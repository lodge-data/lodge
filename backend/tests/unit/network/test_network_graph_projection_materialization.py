"""Network graph projection tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from sqlalchemy import text

import backend.core.network.projections.layout.plan as projection_layout_plan
import backend.core.network.projections.materialization as projection_materialization
import backend.core.network.projections.sql.core as projection_sql_core
from backend.core.network.projections import NETWORK_GRAPH_RANKING_CONTRACT
from backend.tests.support.database_roles import system_scope
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.unit.network.network_graph_projection_helpers import *  # noqa: F403


def test_materializes_stable_coordinates_and_lod_hints(
    db_session: Session,
    project: Project,
) -> None:
    ada, lab, rel = _seed_graph(db_session, project)

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    db_session.refresh(projection)

    assert projection.node_count == 2
    assert projection.edge_count == 1
    assert projection.layout_algorithm == NETWORK_GRAPH_LAYOUT_ALGORITHM
    assert set(projection.metadata_json["projection_stage_timings_sec"]) >= {
        "prepare_entity_stage",
        "prepare_degree_stage",
        "insert_nodes",
        "prepare_node_stage",
        "insert_edges",
    }
    node_rows = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            col(NetworkGraphProjectionNode.projection_id) == projection.id
        )
    ).all()
    edge_rows = db_session.exec(
        select(NetworkGraphProjectionEdge).where(
            col(NetworkGraphProjectionEdge.projection_id) == projection.id
        )
    ).all()
    assert {row.entity_id for row in node_rows} == {ada.id, lab.id}
    assert {row.relationship_id for row in edge_rows} == {rel.id}
    for row in node_rows:
        assert math.isfinite(row.x)
        assert math.isfinite(row.y)
        # component_stable_v2 uses the full non-negative PostgreSQL integer
        # range so degree remains the primary key through degree 65,535.
        assert 0 <= row.lod_rank < 2_147_483_648
    assert 0 <= edge_rows[0].lod_rank < 1_000_000_000
    assert projection.metadata_json["ranking_contract"] == NETWORK_GRAPH_RANKING_CONTRACT

    first_id = projection.id
    first_nodes = {
        row.entity_id: (row.x, row.y, row.degree, row.pagerank, row.betweenness, row.lod_rank)
        for row in node_rows
    }
    rerun = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    db_session.refresh(rerun)

    assert rerun.id == first_id
    rerun_nodes = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            col(NetworkGraphProjectionNode.projection_id) == rerun.id
        )
    ).all()
    assert {
        row.entity_id: (row.x, row.y, row.degree, row.pagerank, row.betweenness, row.lod_rank)
        for row in rerun_nodes
    } == first_nodes
    # The receipt is keyed by graph signature, not by run: materialization.py
    # only records one when ``materialization_event_is_recorded`` says this
    # signature has none. The rerun above changed nothing, so it reuses the
    # signature and must NOT write a second receipt. Asserting exactly one is
    # the idempotency guarantee; the older expectation of one-per-run predates
    # that guard.
    materializations = db_session.exec(
        select(AssetMaterialization).where(
            col(AssetMaterialization.asset_kind) == AssetKind.NETWORK_GRAPH_PROJECTION.value
        )
    ).all()
    assert len(materializations) == 1
    assert materializations[0].metadata_json["graph_signature"] == projection.graph_signature


def test_materialization_does_not_hydrate_live_networkx_graph(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_graph(db_session, project)

    def fail_live_graph(*_args, **_kwargs):
        raise AssertionError("projection materialization must use set-based SQL")

    monkeypatch.setattr(network_analysis, "build_project_graph", fail_live_graph)

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert projection.node_count == 2
    assert projection.edge_count == 1


def test_materialization_prewarms_no_window_without_placed_nodes(
    db_session: Session,
    project: Project,
) -> None:
    """Ranked relational windows stay lazy, and a project with nothing on the
    map does not pay for an empty world artifact."""
    _seed_graph(db_session, project)

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert projection.geo_node_count == 0
    assert "binary_render_windows" not in (projection.metadata_json or {})


def test_projection_row_refresh_does_not_analyze_inside_locked_transaction() -> None:
    """Table analysis belongs after the commit, never inside the locked refresh.

    Asserted on the source rather than through a call, because the refresh path
    previously satisfied this by calling a maintenance function that had been
    emptied to a no-op: the call proved nothing while looking like coverage.
    Analysis now lives only in the post-commit module, which is the property
    worth pinning.
    """

    from pathlib import Path as _Path

    import backend.core.network.projections.materialization_tables as committed_tables

    refresh_source = _Path(projection_sql_core.__file__).read_text(encoding="utf-8")
    committed_source = _Path(committed_tables.__file__).read_text(encoding="utf-8")

    assert "ANALYZE" not in refresh_source
    assert "analyze_table" not in refresh_source
    assert "analyze_table(connection, table_name)" in committed_source
    assert set(committed_tables.PROJECTION_ROW_TABLES) == {
        "network_graph_projection_nodes",
        "network_graph_projection_edges",
    }


def test_committed_projection_maintenance_skips_small_refreshes(
    db_session: Session,
) -> None:
    assert (
        projection_materialization.maintain_committed_network_graph_projection_tables(
            db_session,
            projection_id=uuid.uuid4(),
            projected_rows=49_999,
        )
        is False
    )


def test_committed_materialization_records_bounded_maintenance_result(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_graph(db_session, project)
    monkeypatch.setattr(
        projection_materialization,
        "maintain_committed_network_graph_projection_tables",
        lambda *_args, **_kwargs: False,
    )

    projection = projection_materialization.materialize_committed_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert projection.metadata_json["post_commit_projection_table_maintenance_completed"] is False
    assert "post_commit_projection_table_maintenance_sec" in projection.metadata_json


def test_committed_materialization_fails_when_projection_parent_disappears(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_graph(db_session, project)
    monkeypatch.setattr(
        projection_materialization,
        "maintain_committed_network_graph_projection_tables",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        projection_materialization,
        "prune_orphaned_network_graph_projection_rows",
        lambda *_args, **_kwargs: {},
    )

    original_assert_present = projection_materialization._assert_committed_projection_present
    calls = 0

    def delete_after_first_commit(*args, **kwargs):
        nonlocal calls
        calls += 1
        original_assert_present(*args, **kwargs)
        if calls == 1:
            db_session.execute(
                text("DELETE FROM network_graph_projections WHERE project_id = :project_id"),
                {"project_id": project.id},
            )
            db_session.commit()

    monkeypatch.setattr(
        projection_materialization,
        "_assert_committed_projection_present",
        delete_after_first_commit,
    )

    with pytest.raises(RuntimeError, match="disappeared after post-commit maintenance"):
        projection_materialization.materialize_committed_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )


def test_prunes_orphaned_projection_rows(
    db_session: Session,
    project: Project,
) -> None:
    orphan_projection_id = uuid.uuid4()
    kept_projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="kept-signature",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
    )
    db_session.add(kept_projection)
    db_session.commit()
    kept_node = NetworkGraphProjectionNode(
        tenant_id=project.tenant_id,
        projection_id=kept_projection.id,
        entity_id=uuid.uuid4(),
        x=0,
        y=0,
        lod_rank=0,
    )
    orphan_node = NetworkGraphProjectionNode(
        tenant_id=project.tenant_id,
        projection_id=orphan_projection_id,
        entity_id=uuid.uuid4(),
        x=0,
        y=0,
        lod_rank=0,
    )
    orphan_edge = NetworkGraphProjectionEdge(
        tenant_id=project.tenant_id,
        projection_id=orphan_projection_id,
        relationship_id=uuid.uuid4(),
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_type="mentions",
        lod_rank=0,
    )
    # The row guards refuse a child without its projection; these stand for rows
    # that lost theirs, so they are stored without running the guards.
    with schema_owner(db_session):
        db_session.execute(text("SET LOCAL session_replication_role = replica"))
        db_session.add_all([kept_node, orphan_node, orphan_edge])
        db_session.flush()
        db_session.execute(text("SET LOCAL session_replication_role = origin"))
    kept_node_id = kept_node.id
    orphan_node_id = orphan_node.id
    orphan_edge_id = orphan_edge.id
    db_session.commit()

    # The projection worker prunes; no person can see a row without its projection.
    with system_scope(db_session):
        counts = projection_materialization.prune_orphaned_network_graph_projection_rows(db_session)

    assert counts == {
        "network_graph_projection_nodes": 1,
        "network_graph_projection_edges": 1,
    }
    db_session.expire_all()
    assert (
        db_session.get(NetworkGraphProjectionNode, kept_node_id).projection_id == kept_projection.id
    )
    assert db_session.get(NetworkGraphProjectionNode, orphan_node_id) is None
    assert db_session.get(NetworkGraphProjectionEdge, orphan_edge_id) is None


def test_large_projection_layout_does_not_skip_physics(
    db_session: Session,
    project: Project,
) -> None:
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="test-signature",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
    )
    db_session.add(projection)
    db_session.commit()

    stats = projection_layout_plan._apply_stable_layout(db_session, projection=projection)

    assert stats["layout_nodes"] == 0
    assert stats["layout_mode"] == "multilevel_force"
    assert "layout_skipped_nodes" not in stats
    assert "layout_skip_reason" not in stats
