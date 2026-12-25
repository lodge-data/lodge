"""Protect historical pipeline nodes when the node-type CHECK changes."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest


@pytest.mark.parametrize(
    "module_name,operation,expects_model_predict",
    [
        ("backend.migrations.versions.0479_model_lifecycle", "upgrade", True),
        ("backend.migrations.versions.0479_model_lifecycle", "downgrade", False),
    ],
)
def test_pipeline_node_check_grandfathers_retired_rows(
    module_name: str,
    operation: str,
    expects_model_predict: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = importlib.import_module(module_name)
    migration_op = MagicMock()
    monkeypatch.setattr(migration, "op", migration_op)

    getattr(migration, operation)()

    check_statements = [
        call.args[0]
        for call in migration_op.execute.call_args_list
        if "ck_managed_pipeline_node_type" in call.args[0]
    ]
    assert len(check_statements) == 1
    assert "NOT VALID" in check_statements[0]
    assert ("model_predict" in check_statements[0]) is expects_model_predict


def test_later_node_type_migrations_keep_the_retired_row_guard() -> None:
    versions = Path(__file__).resolve().parents[3] / "migrations" / "versions"
    migrations = [
        path
        for path in versions.glob("*.py")
        if path.name[:4].isdigit() and int(path.name[:4]) >= 451
    ]
    constraint_migrations = [
        path for path in migrations if "ck_managed_pipeline_node_type" in path.read_text()
    ]

    assert constraint_migrations
    for path in constraint_migrations:
        source = path.read_text()
        validating_helper = re.search(
            r"op\.create_check_constraint\(\s*['\"]ck_managed_pipeline_node_type['\"]",
            source,
        )
        assert validating_helper is None, (
            f"{path.name} uses Alembic's validating CHECK helper for a constraint "
            "that must grandfather retired customer rows"
        )
        assert "ADD CONSTRAINT ck_managed_pipeline_node_type" in source
        assert "NOT VALID" in source, (
            f"{path.name} revalidates historical pipeline nodes; use a NOT VALID "
            "CHECK so retired customer rows remain grandfathered"
        )
