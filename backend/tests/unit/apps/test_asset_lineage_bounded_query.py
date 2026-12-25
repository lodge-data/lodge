from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

# Load the application router graph before importing the lineage submodule.
# The API packages intentionally re-export each other's handlers, so importing
# the leaf module first would exercise a package initialization cycle that the
# running application never uses.
import backend.main  # noqa: F401
from backend.api.asset_lineage.graph_types import AssetLevelLineageEdge
from backend.api.asset_lineage_graph import edges as graph
from backend.api.asset_lineage_graph.edges import asset_level_edges_for_frontier
from backend.modules.assets import AssetKind
from backend.modules.lineage import LineageDirection


class _EmptyResult:
    def all(self) -> list[object]:
        return []


class _StatementCaptureSession:
    def __init__(self) -> None:
        self.statements: list[object] = []

    def execute(self, statement: object) -> _EmptyResult:
        self.statements.append(statement)
        return _EmptyResult()


def _sql(statement: object) -> str:
    return str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def test_downstream_fanout_is_split_into_index_ordered_bounded_ranges() -> None:
    session = _StatementCaptureSession()

    edges = asset_level_edges_for_frontier(
        session,
        frontier={(AssetKind.DATATABLE, uuid.uuid4())},
        direction=LineageDirection.DOWNSTREAM,
        tenant_id=uuid.uuid4(),
        limit=451,
    )

    assert edges == []
    assert len(session.statements) == 3
    statements = [_sql(statement) for statement in session.statements]
    assert "asset_edges.downstream_kind < 'entity'" in statements[0]
    assert "asset_edges.downstream_kind > 'entity'" in statements[1]
    assert "asset_edges.downstream_kind = 'entity'" in statements[2]
    assert all("ORDER BY CASE" not in statement for statement in statements)
    assert all(
        "ORDER BY asset_edges.downstream_kind, asset_edges.downstream_id, asset_edges.edge_type"
        in statement
        for statement in statements
    )
    assert all("LIMIT 451" in statement for statement in statements)


def test_upstream_fanout_uses_the_symmetric_neighbor_order() -> None:
    session = _StatementCaptureSession()

    asset_level_edges_for_frontier(
        session,
        frontier={(AssetKind.ENTITY, uuid.uuid4())},
        direction=LineageDirection.UPSTREAM,
        tenant_id=uuid.uuid4(),
        limit=12,
    )

    statements = [_sql(statement) for statement in session.statements]
    assert all(
        "ORDER BY asset_edges.upstream_kind, asset_edges.upstream_id, asset_edges.edge_type"
        in statement
        for statement in statements
    )
    assert all("LIMIT 12" in statement for statement in statements)


def _edge(upstream: uuid.UUID, downstream: uuid.UUID) -> AssetLevelLineageEdge:
    return AssetLevelLineageEdge(
        id=uuid.uuid4(),
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=upstream,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=downstream,
        edge_type="produces",
        edge_count=1,
        has_locator_provenance=False,
        granular_edge_sample_id=uuid.uuid4(),
    )


def _walk(origin, *, direction=LineageDirection.UPSTREAM, max_edges=10):
    return graph.walk_asset_level_lineage(
        Mock(),
        asset_kind=AssetKind.DATATABLE,
        asset_id=origin,
        direction=direction,
        depth=3,
        tenant_id=uuid.uuid4(),
        max_nodes=10,
        max_edges=max_edges,
        max_ms=1000,
    )


@pytest.mark.parametrize("direction", [LineageDirection.UPSTREAM, LineageDirection.DOWNSTREAM])
def test_completed_direction_does_not_report_a_time_limit(monkeypatch, direction):
    clock = [0.0]
    monkeypatch.setattr(graph, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def read(*args, **kwargs):
        clock[0] = 1.5
        return []

    query = Mock(side_effect=read)
    monkeypatch.setattr(graph, "asset_level_edges_for_frontier", query)
    result = _walk(uuid.uuid4(), direction=direction)
    assert result.elapsed_ms == 1500
    assert not result.time_limit_reached
    assert result.edges == []
    query.assert_called_once()


@pytest.mark.parametrize("direction", [LineageDirection.UPSTREAM, LineageDirection.DOWNSTREAM])
def test_time_limit_still_stops_a_nonempty_next_hop(monkeypatch, direction):
    origin, parent = uuid.uuid4(), uuid.uuid4()
    clock = [0.0]
    monkeypatch.setattr(graph, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    edge = (
        _edge(parent, origin) if direction is LineageDirection.UPSTREAM else _edge(origin, parent)
    )

    def read(*args, **kwargs):
        clock[0] = 1.5
        return [edge]

    query = Mock(side_effect=read)
    monkeypatch.setattr(graph, "asset_level_edges_for_frontier", query)
    result = _walk(origin, direction=direction)
    assert result.time_limit_reached
    assert result.edges == [edge]
    assert len(result.nodes) == 2
    assert query.call_count == 2
    assert query.call_args.kwargs["neighbor_refs"] == {
        (AssetKind.DATATABLE, origin),
        (AssetKind.DATATABLE, parent),
    }
    assert query.call_args.kwargs["excluded_edges"] == {
        (
            edge.upstream_kind,
            edge.upstream_id,
            edge.downstream_kind,
            edge.downstream_id,
            edge.edge_type,
        )
    }


def test_empty_direction_does_not_hide_a_timed_out_other_direction(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(graph, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def read(*args, **kwargs):
        clock[0] = 1.5
        return []

    query = Mock(side_effect=read)
    monkeypatch.setattr(graph, "asset_level_edges_for_frontier", query)
    result = _walk(uuid.uuid4(), direction=LineageDirection.BOTH)
    assert result.time_limit_reached
    query.assert_called_once()
    assert query.call_args.kwargs["direction"] is LineageDirection.UPSTREAM


def test_completed_cycle_does_not_report_an_edge_limit(monkeypatch):
    origin, parent = uuid.uuid4(), uuid.uuid4()
    edges = [_edge(parent, origin), _edge(origin, parent)]
    query = Mock(side_effect=[[edges[0]], [edges[1]]])
    monkeypatch.setattr(graph, "asset_level_edges_for_frontier", query)
    result = _walk(origin, max_edges=2)
    assert result.edges == edges
    assert not result.edge_limit_reached
    assert query.call_count == 2


@pytest.mark.parametrize("max_edges", [0, 1])
def test_edge_limit_still_refuses_pending_work(monkeypatch, max_edges):
    origin, parent = uuid.uuid4(), uuid.uuid4()
    query = Mock(return_value=[_edge(parent, origin)])
    monkeypatch.setattr(graph, "asset_level_edges_for_frontier", query)
    result = _walk(origin, max_edges=max_edges)
    assert result.edge_limit_reached
    assert query.call_count == max_edges
