"""Regression coverage for the model-lifecycle node-type constraint."""

from __future__ import annotations

import importlib


def test_node_type_constraint_grandfathers_retired_historical_rows(monkeypatch) -> None:
    migration = importlib.import_module("backend.migrations.versions.0479_model_lifecycle")
    statements: list[str] = []
    monkeypatch.setattr(
        migration.op, "execute", lambda statement: statements.append(str(statement))
    )

    migration._recreate_node_type_check(include_model_predict=True)

    assert len(statements) == 1
    statement = statements[0]
    assert "CHECK (node_type IN" in statement
    assert "'model_predict'" in statement
    assert statement.endswith("NOT VALID")


def test_downgrade_constraint_excludes_model_predict_without_validating_history(
    monkeypatch,
) -> None:
    migration = importlib.import_module("backend.migrations.versions.0479_model_lifecycle")
    statements: list[str] = []
    monkeypatch.setattr(
        migration.op, "execute", lambda statement: statements.append(str(statement))
    )

    migration._recreate_node_type_check(include_model_predict=False)

    assert len(statements) == 1
    statement = statements[0]
    assert "'model_predict'" not in statement
    assert statement.endswith("NOT VALID")
