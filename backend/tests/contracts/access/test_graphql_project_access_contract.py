"""GraphQL project-access boundary contract."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
QUERY_ROOT = REPO_ROOT / "backend" / "api" / "graphql_gateway" / "queries.py"

PROJECT_LIST_FIELDS = {"projects"}
PROJECT_SCOPED_FIELDS = {"project", "documents", "entities"}
# The blessed ways a GraphQL field may establish project access. The point of
# the set is that a field never hand-rolls the decision, not that it uses any
# particular spelling of it.
#
# ``resolve_project_authz`` is the resolver the others are spellings OF. A field
# that calls it directly is using the most direct blessed path.
BLESSED_PROJECT_HELPERS = {
    "resolve_project_authz",
    "verify_project_access",
    "verify_project_role",
    "visible_project_ids",
}


def _call_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if isinstance(func, ast.Name):
            names.add(func.id)
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
    return names


def _query_methods() -> dict[str, ast.FunctionDef]:
    tree = ast.parse(QUERY_ROOT.read_text(), filename=str(QUERY_ROOT))
    methods: dict[str, ast.FunctionDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Query":
            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    methods[item.name] = item
    return methods


def test_graphql_project_fields_use_blessed_project_access_helpers() -> None:
    methods = _query_methods()
    failures: list[str] = []

    for field_name in sorted(PROJECT_LIST_FIELDS):
        calls = _call_names(methods[field_name])
        if "visible_project_ids" not in calls:
            failures.append(f"{field_name}: missing visible_project_ids")

    for field_name in sorted(PROJECT_SCOPED_FIELDS):
        calls = _call_names(methods[field_name])
        if not (calls & BLESSED_PROJECT_HELPERS):
            failures.append(f"{field_name}: missing one of {sorted(BLESSED_PROJECT_HELPERS)}")

    assert not failures, (
        "GraphQL project/document/entity fields must use the same blessed "
        "project-access helpers as REST routes:\n" + "\n".join(failures)
    )
