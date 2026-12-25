"""Unit checks for projection-backed shortest-path traversal."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.api.network.shortest_path import (
    _empty_path_graph,
    _graph_projection_meta,
    _projected_bfs_path,
)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _PathSession:
    def __init__(self, outgoing_rows, incoming_rows):
        self._rows = [outgoing_rows, incoming_rows]
        self.sql: list[str] = []

    def exec(self, stmt):
        self.sql.append(str(stmt))
        return _Result(self._rows.pop(0) if self._rows else [])


def test_projected_shortest_path_uses_directional_projection_edge_queries() -> None:
    projection_id = uuid.uuid4()
    source_id = uuid.uuid4()
    target_id = uuid.uuid4()
    relationship_id = uuid.uuid4()
    edge = SimpleNamespace(
        relationship_id=relationship_id,
        from_entity_id=source_id,
        to_entity_id=target_id,
        lod_rank=0,
    )
    session = _PathSession([edge], [])

    result = _projected_bfs_path(
        session,
        projection=SimpleNamespace(id=projection_id, project_id=uuid.uuid4(), tenant_id=None),
        source_id=source_id,
        target_id=target_id,
    )

    assert result.path == [str(source_id), str(target_id)]
    assert result.edges == [edge]
    assert len(session.sql) == 2
    assert "from_entity_id" in session.sql[0]
    assert "to_entity_id" in session.sql[1]
    assert all(" OR " not in sql for sql in session.sql)


def test_shortest_path_graph_meta_preserves_route_projection_contract() -> None:
    projection = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=None,
        node_count=12,
        edge_count=18,
        community_count=3,
    )
    graph_projection_meta = {
        "status": "fresh",
        "current_signature": "current",
        "signature": "current",
        "active_entity_graph_revision_id": str(uuid.uuid4()),
        "source_revision_manifest_id": str(uuid.uuid4()),
        "can_recompute": True,
        "queued_recompute": False,
    }

    assert (
        _graph_projection_meta(
            projection,
            graph_projection_meta=graph_projection_meta,
        )
        == graph_projection_meta
    )

    # The empty payload's totals are counted over the caller's records, so the
    # builder needs a session. A project with no access tuple answers from the
    # stored projection figures, which keeps this test about the meta contract.
    class _OpenProjectSession:
        def execute(self, *_args, **_kwargs):
            return SimpleNamespace(one=lambda: (False,), scalar_one=lambda: False)

    empty = _empty_path_graph(
        projection,
        session=_OpenProjectSession(),  # type: ignore[arg-type]
        graph_projection_meta=graph_projection_meta,
    )
    assert empty["meta"]["graph_projection"] == graph_projection_meta
    assert empty["meta"]["total_entities"] == 12
    assert empty["meta"]["total_relationships"] == 18
