"""Every branch fork records the full branch point, through one helper.

Rebase replays a copy-on-write edit field by field against
``details["base_snapshot"]``, the Main row as it was when the branch forked it.
A ledger row with only ``base_fingerprint`` can say that Main moved but not
which side changed a field, so rebase refuses it and the operator must pick a
whole-row winner. Datatable and workflow-automation forks recorded only the
fingerprint; on production that left most diverged edits unrebaseable.

Two rules keep that from coming back:

* ``branch_point_details`` is the only production code that spells the
  ``base_fingerprint`` / ``base_snapshot`` keys as a write, so no site can
  record one without the other.
* A ledger write that points a new working copy at a different Main row
  (``logical_resource_id=<main>.id``) passes ``fork_point_details`` in its
  details.
"""

from __future__ import annotations

import ast

import pytest

from backend.tests.contracts.access.production_sources import (
    REPO_ROOT,
    production_python_files,
)

pytestmark = pytest.mark.unit

_KEYS = {"base_fingerprint", "base_snapshot"}
_HELPER = ("backend/core/ontology/branch_fingerprint.py", "branch_point_details")
# Reads the recorded key into a deletion's hash input; it writes no ledger row.
_HASH_INPUT = (
    "backend/modules/project_branches/branch_change_serialization.py",
    "change_fingerprint",
)
_ALLOWED_KEY_WRITERS = {_HELPER, _HASH_INPUT}
_LEDGER_CALLS = {"record_branch_change"}


def _is_key(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value in _KEYS


def _functions(tree: ast.Module) -> dict[ast.AST, str]:
    """Innermost enclosing function name for every node."""

    owner: dict[ast.AST, str] = {}

    def visit(node: ast.AST, name: str) -> None:
        for child in ast.iter_child_nodes(node):
            child_name = (
                child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else name
            )
            owner[child] = child_name
            visit(child, child_name)

    visit(tree, "<module>")
    return owner


def _key_writes(tree: ast.Module) -> list[ast.AST]:
    found: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict) and any(_is_key(key) for key in node.keys):
            found.append(node)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            if _is_key(node.slice):
                found.append(node)
        elif isinstance(node, ast.Call):
            if any(keyword.arg in _KEYS for keyword in node.keywords):
                found.append(node)
            elif (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "setdefault"
                and node.args
                and _is_key(node.args[0])
            ):
                found.append(node)
    return found


def _names_fork_helper(node: ast.AST | None) -> bool:
    return node is not None and any(
        isinstance(inner, ast.Call)
        and isinstance(inner.func, ast.Name)
        and inner.func.id == "fork_point_details"
        for inner in ast.walk(node)
    )


def _points_at_other_row(logical: ast.AST | None, resource: ast.AST | None) -> bool:
    """``logical_resource_id=<main>.id`` for a different ``resource_id`` row."""

    return (
        isinstance(logical, ast.Attribute)
        and logical.attr == "id"
        and resource is not None
        and ast.dump(logical) != ast.dump(resource)
    )


def _fork_writes(tree: ast.Module) -> list[tuple[ast.AST, bool]]:
    """Ledger writes that fork a Main row, and whether they use the helper."""

    found: list[tuple[ast.AST, bool]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name not in _LEDGER_CALLS:
                continue
            kwargs = {keyword.arg: keyword.value for keyword in node.keywords}
            if _points_at_other_row(kwargs.get("logical_resource_id"), kwargs.get("resource_id")):
                found.append((node, _names_fork_helper(kwargs.get("details"))))
        elif isinstance(node, ast.Dict):
            entries = {
                key.value: value
                for key, value in zip(node.keys, node.values)
                if isinstance(key, ast.Constant)
            }
            if _points_at_other_row(entries.get("logical_resource_id"), entries.get("resource_id")):
                found.append((node, _names_fork_helper(entries.get("details"))))
    return found


def _parsed() -> list[tuple[str, ast.Module]]:
    return [
        (path.relative_to(REPO_ROOT).as_posix(), ast.parse(path.read_text(), filename=str(path)))
        for path in production_python_files()
    ]


def test_only_the_helper_writes_branch_point_keys() -> None:
    offenders: list[str] = []
    writers: set[tuple[str, str]] = set()
    for relative, tree in _parsed():
        owner = _functions(tree)
        for node in _key_writes(tree):
            where = (relative, owner.get(node, "<module>"))
            writers.add(where)
            if where not in _ALLOWED_KEY_WRITERS:
                offenders.append(f"{relative}:{getattr(node, 'lineno', '?')} in {where[1]}")
    assert offenders == [], (
        "branch point keys written outside branch_point_details; record the fork with "
        "fork_point_details(main_row) so base_snapshot is never missing:\n" + "\n".join(offenders)
    )
    # The scan must still see the helper, or it proves nothing.
    assert _HELPER in writers


def test_every_fork_records_its_branch_point_through_the_helper() -> None:
    missing: list[str] = []
    forks: set[str] = set()
    for relative, tree in _parsed():
        for node, uses_helper in _fork_writes(tree):
            forks.add(relative)
            if not uses_helper:
                missing.append(f"{relative}:{getattr(node, 'lineno', '?')}")
    assert missing == [], (
        "a ledger write points a working copy at a Main row without fork_point_details; "
        "rebase cannot replay that edit field by field:\n" + "\n".join(missing)
    )
    known = {
        "backend/core/tables/ingestion/branch_snapshot.py",
        "backend/modules/managed_pipelines/definitions/branching.py",
        "backend/modules/project_branches/copy_on_write.py",
        "backend/modules/project_branches/copy_on_write_bulk.py",
    }
    assert known <= forks, f"fork scan lost known fork sites: {sorted(known - forks)}"
