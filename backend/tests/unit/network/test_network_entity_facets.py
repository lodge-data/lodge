"""Unit checks for projection-backed entity facet queries."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.api.network.entity_facets import projected_neighbor_type_counts


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _FacetSession:
    def __init__(self):
        self.sql: list[str] = []
        self.params: list[dict] = []

    def execute(self, stmt, params):
        self.sql.append(str(stmt))
        self.params.append(dict(params))
        return _Result(
            [
                SimpleNamespace(relationship_type="cites", edge_count=1),
                SimpleNamespace(relationship_type="works_at", edge_count=2),
            ]
        )


def test_neighbor_type_counts_are_one_directional_statement_with_admission() -> None:
    projection_id = uuid.uuid4()
    project_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    session = _FacetSession()

    payload = projected_neighbor_type_counts(
        session,
        projection=SimpleNamespace(id=projection_id, project_id=project_id),
        entity_id=entity_id,
    )

    assert payload == {
        "relationship_types": {"cites": 1, "works_at": 2},
        "total": 3,
        "source": "network_graph_projection",
    }
    assert len(session.sql) == 1
    sql = session.sql[0]
    assert "UNION ALL" in sql
    # The admission gate may use OR; the two edge scans may not.
    edge_scans = sql[: sql.index("SELECT relationship_type, count(*)")]
    assert "UNION ALL" in edge_scans and " OR " not in edge_scans
    assert "lodge_denied_access_operations" in sql, "aggregate refusals are asked in SQL"
    params = session.params[0]
    assert params["projection_id"] == projection_id
    assert params["project_id"] == project_id
    assert params["neighbor_entity_operations"] == ["aggregate"]
    assert params["neighbor_relationship_operations"] == ["aggregate"]
