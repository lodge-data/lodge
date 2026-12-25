"""Unchanged cleanup must not rebuild every property value in PostgreSQL."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.unit.tabular.test_tabular_materialization_property_purge import (
    _add_profile,
    _materialize,
    _player_table_and_mapping,
    _the_player,
)


@pytest.mark.parametrize(
    "action_writeback",
    [{}, {"properties": {"owned_note": None}}, {"properties": {"owned_note": {"audit": "kept"}}}],
)
def test_unchanged_properties_do_not_execute_json_reconstruction(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    action_writeback: dict[str, Any],
) -> None:
    names = [f"metric_{index}" for index in range(60)]
    table, mapping = _player_table_and_mapping(db_session, project, names)
    rows = [{"player_id": "P1", "player_name": "Unchanged", **dict.fromkeys(names, "7")}]
    _materialize(db_session, mapping=mapping, table=table, rows=rows)
    _add_profile(
        db_session, project, _the_player(db_session, project), action_writeback=action_writeback
    )
    _materialize(db_session, mapping=mapping, table=table, rows=rows)
    execute = db_session.execute
    plans: list[dict[str, Any]] = []

    def inspect_purge(statement: Any, params: Any = None, **kwargs: Any) -> Any:
        sql = str(statement)
        if "WITH protected AS MATERIALIZED" in sql and "UPDATE entities entity_row" in sql:
            # Run the actual shipped UPDATE under EXPLAIN. This is an unchanged
            # page, so it returns no rows; the plan proves the costly aggregate
            # was never entered rather than merely confirming a zero write count.
            plan = execute(text("EXPLAIN (ANALYZE, FORMAT JSON) " + sql), params).scalar_one()
            plans.append(plan[0]["Plan"])
        return execute(statement, params, **kwargs)

    monkeypatch.setattr(db_session, "execute", inspect_purge)
    _materialize(db_session, mapping=mapping, table=table, rows=rows)

    def nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
        return [plan, *(node for child in plan.get("Plans", []) for node in nodes(child))]

    assert plans, "The real materialization cleanup path must execute"
    reconstructions = [
        node for plan in plans for node in nodes(plan) if node.get("Function Name") == "jsonb_each"
    ]
    assert reconstructions, "EXPLAIN must expose the reconstruction subplan"
    assert all(node["Actual Loops"] == 0 for node in reconstructions)
