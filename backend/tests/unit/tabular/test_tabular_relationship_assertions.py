"""Contracts for the compact tabular relationship assertion identity."""

from __future__ import annotations

import uuid
from importlib import import_module

import pytest

from backend.core.project_branches.contract_tables import MAIN_NAMESPACE_ID
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    LEDGER_MODE_ENV,
    branch_scope_id,
    tabular_assertion_id,
    tabular_relationship_ledger_mode,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def test_assertion_identity_is_stable_and_branch_independent() -> None:
    assert tabular_assertion_id("v1:example-key") == uuid.UUID(
        "53e6c61c-9644-5994-b5e5-67e399abf676"
    )
    branch_id = uuid.uuid4()
    assert branch_scope_id(None) == MAIN_NAMESPACE_ID
    assert branch_scope_id(branch_id) == branch_id


def test_reader_first_rollout_defaults_to_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(LEDGER_MODE_ENV, raising=False)
    assert tabular_relationship_ledger_mode() == "legacy"
    monkeypatch.setenv(LEDGER_MODE_ENV, "invalid")
    with pytest.raises(ValueError, match="legacy, dual, compact, or bundled"):
        tabular_relationship_ledger_mode()


def test_materialization_caches_relationship_ledger_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LEDGER_MODE_ENV, "dual")
    result = MaterializedRows()
    monkeypatch.setenv(LEDGER_MODE_ENV, "legacy")
    assert result.relationship_ledger_mode == "dual"


def test_migration_downgrade_refuses_to_drop_compact_only_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = import_module(
        "backend.migrations.versions.0506_compact_tabular_relationship_assertions"
    )

    class _Connection:
        @staticmethod
        def scalar(_statement: object) -> bool:
            return True

    monkeypatch.setattr(migration.op, "get_bind", lambda: _Connection())
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda _statement: pytest.fail("unsafe downgrade started dropping schema"),
    )

    with pytest.raises(RuntimeError, match="compact-only relationship evidence"):
        migration.downgrade()


def test_migration_view_preserves_row_and_cell_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = import_module(
        "backend.migrations.versions.0506_compact_tabular_relationship_assertions"
    )
    statements: list[str] = []

    monkeypatch.setattr(migration.op, "create_table", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(migration.op, "create_index", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(migration.op, "execute", statements.append)

    migration.upgrade()

    assert len(statements) == 1
    view_sql = statements[0]
    assert (
        "'transaction_id', source_row.source_transaction_id\n"
        "                )\n"
        "                || CASE"
    ) in view_sql
    assert "WHEN jsonb_array_length(compact.source_columns) = 1" in view_sql
    assert "'cell', jsonb_build_object(" in view_sql
    assert "WHEN jsonb_array_length(compact.source_columns) > 1" in view_sql
    assert "jsonb_build_object('columns', compact.source_columns)" in view_sql
