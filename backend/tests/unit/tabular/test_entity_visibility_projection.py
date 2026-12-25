"""Fast governed identity reads used by materialized aggregate projections."""

import uuid

import pytest

from backend.modules.ontology.entity_visibility import EntityVisibility

pytestmark = pytest.mark.unit


def test_projection_rows_keep_visibility_guards_without_listing_order() -> None:
    captured: dict[str, object] = {}

    class _Result:
        def all(self):
            return [
                (
                    uuid.UUID(int=1),
                    "player",
                    "Ada",
                    3,
                )
            ]

    class _Session:
        def execute(self, statement, params):
            captured["sql"] = statement.text
            captured["params"] = params
            return _Result()

    visibility = EntityVisibility(
        session=_Session(),
        with_clause="WITH guarded AS (SELECT 1)",
        from_clause="FROM entities entity_row",
        where_clause="WHERE entity_row.id = ANY(CAST(:entity_ids AS uuid[]))",
        params={"entity_ids": [uuid.UUID(int=1)]},
        operation="read",
    )

    rows = visibility.projection_rows()

    assert [row.entity_id for row in rows] == [uuid.UUID(int=1)]
    assert rows[0].canonical_name == "Ada"
    sql = str(captured["sql"])
    assert "FROM entities entity_row" in sql
    assert "WHERE entity_row.id = ANY" in sql
    assert "ORDER BY" not in sql
    assert "count(*) OVER" not in sql
    assert "entity_row.properties" not in sql
