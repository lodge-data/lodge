"""Contracts for repairing relationship tombstones omitted by cleanup."""

from __future__ import annotations

import importlib

import pytest

pytestmark = pytest.mark.unit


def test_repair_marks_only_missing_rows_on_unpromoted_active_branches(monkeypatch) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0477_repair_missing_branch_relationship_changes"
    )
    statements: list[str] = []
    monkeypatch.setattr(
        migration.op, "execute", lambda statement: statements.append(str(statement))
    )

    migration.upgrade()

    sql = "\n".join(statements)
    assert "UPDATE project_branch_changes AS change" in sql
    assert "change_type = 'deleted'" in sql
    assert "branch.status = 'active'" in sql
    assert "branch.merged_at IS NULL" in sql
    assert "change.resource_kind = 'relationship'" in sql
    assert "relationship.project_branch_id = change.branch_id" in sql
    assert "NOT EXISTS" in sql
    assert "DELETE FROM" not in sql
