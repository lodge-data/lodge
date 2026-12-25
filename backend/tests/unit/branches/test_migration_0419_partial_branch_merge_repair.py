"""Contracts for repairing branches whose promotion outlived cleanup."""

from __future__ import annotations

import importlib

import pytest

pytestmark = pytest.mark.unit


def test_repair_rebases_audits_rehomes_conversations_and_reopens_cleanup(monkeypatch) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0419_repair_partial_branch_merges"
    )
    statements: list[str] = []
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda statement: statements.append(str(statement)),
    )

    migration.upgrade()

    sql = "\n".join(statements)
    assert "UPDATE ontology_operation_runs AS run" in sql
    assert "target_entity_id = change.logical_resource_id" in sql
    assert "jsonb_array_elements_text(run.target_entity_ids)" in sql
    assert "UPDATE ontology_operation_events AS event" in sql
    assert "UPDATE ontology_projection_runs AS projection" in sql
    assert "UPDATE conversation_workspace_tabs" in sql
    assert "UPDATE conversations AS conversation" in sql
    assert "SET status = 'merging'" in sql
    assert "run.status = 'failed'" in sql
    assert "INSERT INTO project_branch_merge_runs" in sql
    assert "'cleanup_retry', true" in sql
    assert "'recovered_from_run_id'" in sql
    assert "DELETE" not in sql
