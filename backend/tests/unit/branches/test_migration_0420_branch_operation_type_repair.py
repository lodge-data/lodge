"""Contract checks for the partial-merge operation-type repair."""

from __future__ import annotations

import importlib
import inspect


def test_migration_repairs_operation_type_dependencies_and_requeues_cleanup() -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0420_repair_branch_operation_types"
    )
    source = inspect.getsource(migration.upgrade)

    assert migration.down_revision == "0419"
    assert "SET operation_type_id = main_type.id" in source
    assert "SET project_branch_id = NULL" in source
    assert "run.operation_type_id = operation_type.id" in source
    assert "'cleanup_retry', true" in source
    assert "active.status IN ('queued', 'running', 'stalled', 'cancelling')" in source
