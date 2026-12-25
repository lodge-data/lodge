"""Connector materialization must preserve existing table rows by default."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.tables.transactions import commit_append, commit_snapshot, commit_upsert

pytestmark = pytest.mark.unit

CONNECTOR_SOURCES = Path(__file__).parents[3] / "core" / "connectors" / "sources"


def _dangerous_connector_writes() -> list[str]:
    findings: list[str] = []
    for path in CONNECTOR_SOURCES.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                is_snapshot = (
                    keyword.arg == "write_mode"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value == "snapshot"
                )
                allows_destructive_fallback = (
                    keyword.arg == "snapshot_on_missing_files"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is True
                )
                if is_snapshot or allows_destructive_fallback:
                    findings.append(f"{path.relative_to(CONNECTOR_SOURCES)}:{node.lineno}")
    return findings


def test_connector_table_helper_defaults_to_non_destructive_upsert() -> None:
    signature = inspect.signature(commit_tabular_table)
    parameter = signature.parameters["write_mode"]
    assert parameter.default == "upsert"
    assert "snapshot" not in str(parameter.annotation)


def test_connector_sources_cannot_replace_existing_table_history() -> None:
    assert _dangerous_connector_writes() == [], (
        "Connector-owned table writes must append or upsert. Snapshot writes and "
        "snapshot-on-error fallbacks can replace a system-of-record table with a "
        "partial rerun. Use stable source keys and an idempotent upsert instead."
    )


@pytest.mark.parametrize("writer", [commit_snapshot, commit_append, commit_upsert])
def test_all_table_commits_take_the_shared_writer_lock(writer) -> None:
    tree = ast.parse(inspect.getsource(writer))
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "_acquire_datatable_write_lock" in calls
