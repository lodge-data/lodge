"""Contract for the retired-branch conversation backfill."""

from __future__ import annotations

import importlib

import pytest

pytestmark = pytest.mark.unit
MIGRATION_TABLE_ORDER = ["conversation_agent_goals", "messages", "conversations"]


def test_backfill_clears_active_tab_before_detaching_conversation_rows(monkeypatch) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0414_rehome_retired_branch_conversations"
    )
    statements: list[str] = []
    monkeypatch.setattr(
        migration.op, "execute", lambda statement: statements.append(str(statement))
    )

    migration.upgrade()

    assert len(statements) == 5
    assert "UPDATE conversations AS c" in statements[0]
    assert "SET active_tab_id = NULL" in statements[0]
    assert "UPDATE conversation_workspace_tabs" in statements[1]
    assert "closed_at = COALESCE(closed_at, CURRENT_TIMESTAMP)" in statements[1]
    for statement, table in zip(statements[2:], MIGRATION_TABLE_ORDER, strict=True):
        assert f"UPDATE {table}" in statement
    assert all("project_branch_id = NULL" in statement for statement in statements[1:])
    assert all("DELETE" not in statement for statement in statements)
