"""Unit checks for projection-backed entity network metrics."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.api.network.entity_metrics import projected_entity_metrics


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def one(self):
        return self._rows

    def one_or_none(self):
        return self._rows

    def scalar_one(self):
        return self._rows

    def all(self):
        return self._rows


class _MetricsSession:
    """Fake session for a project whose reads are the same for every caller."""

    def __init__(self, node, edges):
        self.node = node
        self.edges = edges
        self.statements: list[str] = []
        self.all_params: list[dict] = []

    def exec(self, _stmt):
        return _Result(self.node)

    def execute(self, stmt, params):
        self.statements.append(str(stmt))
        self.all_params.append(dict(params))
        if "lodge_project_has_graph_restrictions" in str(stmt):
            # graph_restrictions, cross_project_links: an unrestricted graph.
            return _Result((False, False))
        return _Result(self.edges)


def test_metrics_count_directions_with_one_index_shaped_statement() -> None:
    projection_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    other = uuid.uuid4()
    edges = [
        SimpleNamespace(relationship_id=uuid.uuid4(), from_entity_id=entity_id, to_entity_id=other),
        SimpleNamespace(relationship_id=uuid.uuid4(), from_entity_id=entity_id, to_entity_id=other),
        SimpleNamespace(relationship_id=uuid.uuid4(), from_entity_id=other, to_entity_id=entity_id),
    ]
    session = _MetricsSession(
        SimpleNamespace(degree=3, pagerank=0.25, betweenness=0.5, community=2, lod_rank=8),
        edges,
    )

    metrics = projected_entity_metrics(
        session,
        projection=SimpleNamespace(id=projection_id, project_id=uuid.uuid4()),
        entity_id=entity_id,
    )

    assert metrics["out_degree"] == 2
    assert metrics["in_degree"] == 1
    assert metrics["degree"] == 3
    assert metrics["pagerank"] == 0.25, "a caller-independent project keeps graph figures"
    edge_sql = session.statements[-1]
    assert "UNION ALL" in edge_sql
    assert " OR " not in edge_sql
    assert session.all_params[-1] == {"projection_id": projection_id, "entity_id": entity_id}
