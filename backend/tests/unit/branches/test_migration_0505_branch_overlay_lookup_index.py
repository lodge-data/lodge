from __future__ import annotations

import importlib
from unittest.mock import MagicMock, call

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0505_branch_overlay_lookup_index"
)


def test_upgrade_builds_retry_safe_exact_overlay_index(monkeypatch) -> None:
    ensure = MagicMock()
    monkeypatch.setattr(MIGRATION, "ensure_index_concurrently", ensure)

    MIGRATION.upgrade()

    assert ensure.call_args == call(
        MIGRATION.op,
        index_name="ix_project_branch_changes_overlay_lookup",
        table_name="project_branch_changes",
        columns=["branch_id", "resource_kind", "logical_resource_id"],
        expected_fragments=("(branch_id, resource_kind, logical_resource_id)",),
    )


def test_downgrade_drops_overlay_index_online(monkeypatch) -> None:
    drop = MagicMock()
    monkeypatch.setattr(MIGRATION, "drop_index_concurrently", drop)

    MIGRATION.downgrade()

    drop.assert_called_once_with(
        MIGRATION.op,
        "ix_project_branch_changes_overlay_lookup",
    )
