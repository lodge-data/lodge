"""Sacred contract: owner privileges stay narrow.

The runtime connects as a non-owner role so row-level security can bind it.
Two escape hatches give it owner-level effects, and both must stay narrow:

1. The SECURITY DEFINER functions from migration 0630 (asset tables, vector
   collections, scratch truncation, ANALYZE). Runtime code must call them
   through :mod:`backend.core.db.owner_operations` instead of issuing the
   owner-only statement itself, which would fail (DDL, TRUNCATE) or silently
   do nothing (ANALYZE) under the runtime role.
2. :func:`backend.core.db.owner_operations.maintenance_connection`, an owner
   connection for VACUUM, REINDEX, and CHECKPOINT only. It bypasses row-level
   security, so every caller is listed here and reviewed.

3. Reviewed system workers use bounded SQL and vector pools. Their factories
   and every checkout reject HTTP requests and principal jobs; runtime code
   dispatches to these factories only inside an explicit system worker scope.

Operator scripts that perform DDL connect on the owner URL; they are listed
with the other owner-URL readers.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from sqlmodel import SQLModel

import backend.models.registry  # noqa: F401 -- load the complete model metadata
from backend.tests.contracts.access.production_sources import (
    BACKEND_ROOT,
    REPO_ROOT,
    production_python_files,
)

pytestmark = pytest.mark.contract

_OWNER_OPERATIONS = BACKEND_ROOT / "core" / "db" / "owner_operations.py"

MAINTENANCE_CONNECTION_CALLERS = {
    "backend/modules/ontology/e2e_scale/storage/__init__.py",
    "backend/modules/ontology/identity_resolution/runs/reset_maintenance.py",
    "backend/modules/ontology/identity_resolution/runs/run_maintenance.py",
}

# Files whose SQL targets a local SQLite or DuckDB store, never Postgres.
NON_POSTGRES_STORES = {
    "backend/modules/ontology/tabular_mapping/materialization/identity_file_index.py",
}

OWNER_URL_READERS = {
    "backend/core/db/urls.py",
    "backend/core/db/owner_operations.py",
    "backend/core/ops/backup/__init__.py",
    "backend/core/tables/iceberg/catalog.py",
    # System-only factories; scope guards and actual role validation are
    # exercised by test_worker_database_access with real pooled connections.
    "backend/workers/system_database.py",
    "backend/workers/system_vectors.py",
    # Operator script: validating NOT VALID constraints is DDL.
    "backend/scripts/repairs/relabel_unbranched_rows_to_main.py",
}

_OWNER_ONLY_STATEMENT = re.compile(
    r"\b(?:ANALYZE|TRUNCATE(?:\s+TABLE)?|DROP\s+TABLE(?:\s+IF\s+EXISTS)?|"
    r"ALTER\s+TABLE|REFRESH\s+MATERIALIZED\s+VIEW|CREATE\s+(?:UNIQUE\s+)?INDEX"
    r"(?:\s+CONCURRENTLY)?(?:\s+IF\s+NOT\s+EXISTS)?\s+\w+\s+ON|CREATE\s+TABLE"
    r"(?:\s+IF\s+NOT\s+EXISTS)?)\s+(?:ONLY\s+)?\"?([a-z_][a-z0-9_]*)",
    re.IGNORECASE,
)


# A statement that begins with a maintenance command. Bare words (rejection
# lists) and prose ("Run VACUUM ...") do not match.
_MAINTENANCE_STATEMENT = re.compile(r"^\s*(?:VACUUM|REINDEX|CLUSTER)\b(?=\s*\(|\s+[\w\"{])")


def _relative(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _names_used(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return names


def _docstring_nodes(tree: ast.AST) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                nodes.add(id(body[0].value))
    return nodes


def _sql_literals(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    docstrings = _docstring_nodes(tree)
    literals: list[str] = []
    for node in ast.walk(tree):
        if id(node) in docstrings:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            literals.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            literals.append(
                "".join(
                    part.value if isinstance(part, ast.Constant) else " {expr} "
                    for part in node.values
                )
            )
    return literals


def test_only_reviewed_modules_open_the_owner_maintenance_connection() -> None:
    callers = {
        _relative(path)
        for path in production_python_files()
        if path != _OWNER_OPERATIONS and "maintenance_connection" in _names_used(path)
    }
    assert callers == MAINTENANCE_CONNECTION_CALLERS


def test_only_reviewed_modules_resolve_the_owner_url() -> None:
    readers = {
        _relative(path)
        for path in production_python_files()
        if {"owner_database_url", "database_migration_url"} & _names_used(path)
    }
    assert readers <= OWNER_URL_READERS, readers - OWNER_URL_READERS


def test_only_maintenance_callers_issue_maintenance_statements() -> None:
    # VACUUM and REINDEX need the owner and fail or skip silently as the
    # runtime role, so they belong on the reviewed owner maintenance path.
    issuers = {
        _relative(path)
        for path in production_python_files()
        if _relative(path) not in NON_POSTGRES_STORES
        and any(_MAINTENANCE_STATEMENT.match(literal) for literal in _sql_literals(path))
    }
    assert issuers <= MAINTENANCE_CONNECTION_CALLERS, issuers - MAINTENANCE_CONNECTION_CALLERS


def test_runtime_code_never_issues_owner_only_statements_on_governed_tables() -> None:
    governed = set(SQLModel.metadata.tables)
    violations: list[str] = []
    for path in production_python_files():
        if _relative(path) in NON_POSTGRES_STORES:
            continue
        for literal in _sql_literals(path):
            for match in _owner_only_targets(literal):
                if match in governed:
                    violations.append(f"{_relative(path)}: {match}")
    assert violations == [], (
        "use backend.core.db.owner_operations instead of owner-only SQL: " + ", ".join(violations)
    )


def _owner_only_targets(literal: str) -> list[str]:
    return [match.group(1).lower() for match in _OWNER_ONLY_STATEMENT.finditer(literal)]
