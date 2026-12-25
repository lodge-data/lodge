"""Database-backed contracts for the multilevel network projection layout."""

from __future__ import annotations

import math
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.core.network.projections.layout.materialize as layout_materialization
import backend.core.network.projections.layout.scale_sql as layout_scale_sql
from backend.core.network.projections.contracts import (
    NETWORK_GRAPH_LAYOUT_NODE_ENGINE,
    NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE,
)
from backend.core.network.projections.layout.scale_sql import (
    prepare_layout_node_index,
    read_layout_edges,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
)
from backend.tests.unit.network.network_projection_layout_helpers import (
    chain_projection,
    coordinates,
)

pytestmark = pytest.mark.unit


def test_a_large_graph_takes_the_physics_path_not_a_bounded_placement(
    db_session: Session,
    project: Project,
) -> None:
    """The size that used to be routed around the physics now runs it."""

    projection = chain_projection(db_session, project, node_count=4_096)

    stats = layout_materialization.apply_stable_layout(db_session, projection=projection)

    assert stats["layout_mode"] == "multilevel_force"
    assert stats["layout_nodes"] == 4_096
    assert stats["layout_updated_nodes"] == 4_096
    assert stats["layout_components"] == 1
    assert stats["layout_multilevel_components"] == 1
    assert int(stats["layout_levels"]) >= 2
    assert (
        db_session.execute(
            text(
                "SELECT count(*) FROM network_graph_projection_nodes "
                "WHERE projection_id = :projection_id AND (x IS NULL OR y IS NULL "
                "OR x NOT BETWEEN -1e100 AND 1e100 OR y NOT BETWEEN -1e100 AND 1e100)"
            ),
            {"projection_id": projection.id},
        ).scalar_one()
        == 0
    )


def test_layout_is_deterministic_and_idempotent_against_the_database(
    db_session: Session,
    project: Project,
) -> None:
    projection = chain_projection(db_session, project, node_count=600)

    first = layout_materialization.apply_stable_layout(db_session, projection=projection)
    placed = coordinates(db_session, projection.id)
    second = layout_materialization.apply_stable_layout(db_session, projection=projection)

    assert first["layout_updated_nodes"] == 600
    # Nothing moved on the second pass: the layout is a pure function of the
    # topology, which is what lets the stage above it skip on an unchanged
    # fingerprint without stranding coordinates the new run would not produce.
    assert second["layout_updated_nodes"] == 0
    assert coordinates(db_session, projection.id) == placed


def test_changing_the_topology_moves_the_layout(
    db_session: Session,
    project: Project,
) -> None:
    projection = chain_projection(db_session, project, node_count=600)
    layout_materialization.apply_stable_layout(db_session, projection=projection)
    before = coordinates(db_session, projection.id)

    bridge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=list(before)[0],
        to_entity_id=list(before)[-1],
        relationship_type="bridge",
        properties={},
    )
    db_session.add(bridge)
    db_session.flush()
    db_session.add(
        NetworkGraphProjectionEdge(
            tenant_id=project.tenant_id,
            projection_id=projection.id,
            relationship_id=bridge.id,
            from_entity_id=list(before)[0],
            to_entity_id=list(before)[-1],
            relationship_type="bridge",
            lod_rank=0,
        )
    )
    db_session.flush()

    layout_materialization.apply_stable_layout(db_session, projection=projection)

    assert coordinates(db_session, projection.id) != before


def test_disconnected_components_stay_separated_on_the_canvas(
    db_session: Session,
    project: Project,
) -> None:
    """Two chains with no edge between them must land in distinct regions."""

    projection = chain_projection(db_session, project, node_count=400)
    db_session.execute(
        text(
            "DELETE FROM network_graph_projection_edges "
            "WHERE projection_id = :projection_id AND lod_rank = 200"
        ),
        {"projection_id": projection.id},
    )

    stats = layout_materialization.apply_stable_layout(db_session, projection=projection)

    assert stats["layout_components"] == 2
    rows = db_session.execute(
        text(
            "SELECT n.x, n.y, e.lod_rank FROM network_graph_projection_nodes n "
            "JOIN network_graph_projection_edges e ON e.from_entity_id = n.entity_id "
            "AND e.projection_id = n.projection_id WHERE n.projection_id = :projection_id"
        ),
        {"projection_id": projection.id},
    ).all()
    left = [(row.x, row.y) for row in rows if row.lod_rank < 200]
    right = [(row.x, row.y) for row in rows if row.lod_rank > 200]
    left_center = (
        sum(x for x, _ in left) / len(left),
        sum(y for _, y in left) / len(left),
    )
    right_center = (
        sum(x for x, _ in right) / len(right),
        sum(y for _, y in right) / len(right),
    )
    spread = max(math.dist(left_center, point) for point in left)
    assert math.dist(left_center, right_center) > spread


def test_an_empty_projection_writes_nothing(
    db_session: Session,
    project: Project,
) -> None:
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="empty",
        layout_algorithm="test-multilevel",
    )
    db_session.add(projection)
    db_session.flush()

    stats = layout_materialization.apply_stable_layout(db_session, projection=projection)

    assert stats["layout_nodes"] == 0
    assert stats["layout_updated_nodes"] == 0


def test_a_single_node_projection_is_placed_at_the_origin(
    db_session: Session,
    project: Project,
) -> None:
    projection = chain_projection(db_session, project, node_count=1)

    stats = layout_materialization.apply_stable_layout(db_session, projection=projection)

    assert stats["layout_nodes"] == 1
    assert list(coordinates(db_session, projection.id).values()) == [(0.0, 0.0)]


def test_topology_reaches_python_as_dense_integer_indices(
    db_session: Session,
    project: Project,
) -> None:
    """No UUID crosses into the layout: a million of them is 60 MB of objects."""

    projection = chain_projection(db_session, project, node_count=32)

    node_count = prepare_layout_node_index(db_session, projection_id=projection.id)
    edges = read_layout_edges(db_session, projection_id=projection.id)

    assert node_count == 32
    assert edges.dtype.kind == "i"
    assert edges.shape == (31, 2)
    assert int(edges.min()) >= 0
    assert int(edges.max()) < node_count


def test_coordinates_are_written_in_bounded_set_based_chunks(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One UPDATE per batch, never one per node and never one for a million."""

    projection = chain_projection(db_session, project, node_count=250)
    monkeypatch.setattr(layout_scale_sql, "_LAYOUT_WRITE_CHUNK_ROWS", 100)
    writes: list[Any] = []
    original = Session.execute

    def counting(self: Session, statement: Any, *args: Any, **kwargs: Any) -> Any:
        if statement is layout_scale_sql._WRITE_SQL:
            writes.append(args[0] if args else kwargs.get("params"))
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", counting)
    layout_materialization.apply_stable_layout(db_session, projection=projection)

    assert len(writes) == 3
    assert [len(params["xs"]) for params in writes] == [100, 100, 50]
    assert [params["first_index"] for params in writes] == [0, 100, 200]


def test_the_edge_read_opens_a_server_side_cursor_planned_for_the_whole_result(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Millions of edges must reach numpy in partitions, not as one buffered result.

    ``stream_results`` set on a session's already-open connection is silently
    ignored, which buffers every row as a ``Row`` object before the first one
    reaches numpy. It has to ride on the statement -- and the query has to be
    planned for the whole result, or the cursor plan picks nested loops over
    the two node-index joins and never finishes.
    """

    projection = chain_projection(db_session, project, node_count=64)
    prepare_layout_node_index(db_session, projection_id=projection.id)
    options: list[dict[str, Any]] = []
    plans: list[str] = []
    original = Session.execute

    def recording(self: Session, statement: Any, *args: Any, **kwargs: Any) -> Any:
        text_of = str(getattr(statement, "text", ""))
        if "cursor_tuple_fraction" in text_of:
            plans.append(text_of)
        if "network_graph_projection_edges" in text_of:
            options.append(dict(statement.get_execution_options()))
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", recording)
    edges = read_layout_edges(db_session, projection_id=projection.id)

    assert edges.shape == (63, 2)
    assert plans == ["SET LOCAL cursor_tuple_fraction = 1.0"]
    assert options == [
        {
            "stream_results": True,
            "max_row_buffer": layout_scale_sql._LAYOUT_EDGE_READ_CHUNK_ROWS,
        }
    ]


def test_the_run_report_carries_bounded_per_level_physics_evidence(
    db_session: Session,
    project: Project,
) -> None:
    """A duration alone cannot distinguish physics from a cheap placement."""

    projection = chain_projection(db_session, project, node_count=4_096)

    stats = layout_materialization.apply_stable_layout(db_session, projection=projection)

    evidence = str(stats["layout_level_evidence"])
    assert stats["layout_engine"] in (
        NETWORK_GRAPH_LAYOUT_NODE_ENGINE,
        NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE,
    )
    assert evidence
    assert evidence.count(";") + 1 <= layout_materialization._LEVEL_EVIDENCE_LIMIT + 1
    for entry in evidence.split("; "):
        if entry.startswith("+"):
            continue
        assert entry.endswith("s")
        assert entry.split("n/")[0].isdigit()
