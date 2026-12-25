from __future__ import annotations

import importlib
from unittest.mock import MagicMock

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0507_resolution_claim_coverage_certificates"
)


def test_migration_tracks_every_claim_coverage_input_without_projection_churn(
    monkeypatch,
) -> None:
    execute = MagicMock()
    monkeypatch.setattr(MIGRATION.op, "execute", execute)

    MIGRATION.upgrade()

    sql = "\n".join(str(call.args[0]) for call in execute.call_args_list)
    for table_name in MIGRATION._INPUT_TABLES:
        assert f"AFTER INSERT ON {table_name}" in sql
        assert f"AFTER DELETE ON {table_name}" in sql
    for table_name in MIGRATION._STATEMENT_UPDATE_TABLES:
        assert f"AFTER UPDATE ON {table_name}" in sql
        assert f"AFTER UPDATE OF project_id, project_branch_id\n        ON {table_name}" not in sql

    assert "AFTER UPDATE ON ontology_projection_runs" not in sql
    assert "AFTER UPDATE OF project_id, project_branch_id" in sql
    assert "OLD.project_id IS DISTINCT FROM NEW.project_id" in sql
    assert "OLD.project_branch_id IS DISTINCT FROM NEW.project_branch_id" in sql
    assert "FOR EACH ROW" in sql


def test_migration_downgrade_removes_all_triggers_and_functions(monkeypatch) -> None:
    execute = MagicMock()
    monkeypatch.setattr(MIGRATION.op, "execute", execute)

    MIGRATION.downgrade()

    sql = "\n".join(str(call.args[0]) for call in execute.call_args_list)
    for table_name in MIGRATION._INPUT_TABLES:
        for operation in ("insert", "update", "delete"):
            assert f"trg_{table_name}_claim_coverage_{operation}" in sql
    assert "bump_resolution_claim_coverage_generation_new" in sql
    assert "bump_resolution_claim_coverage_generation_old" in sql
    assert "bump_resolution_claim_coverage_generation_update" in sql
    assert "bump_resolution_claim_coverage_generation_projection_update" in sql
