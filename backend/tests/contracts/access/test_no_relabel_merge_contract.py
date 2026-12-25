"""No code path merges a branch by relabelling its graph rows to Main.

A merge makes a branch's rows of the layered tables Main by membership
(docs/architecture/project-branch-layered-main.md); only compaction later relabels them, in
throttled batches that nothing waits for. Relabelling them in a merge is the
O(branch) rewrite that can take days, so this contract rejects any
production statement that sets ``project_branch_id`` to NULL on a layered
table (``LAYERED_TABLES``) outside the compaction modules, whether spelled in
SQL (``UPDATE <table> ... SET project_branch_id = NULL``) or through the ORM
(``update(Model)...values(project_branch_id=None)``).
"""

from __future__ import annotations

import ast
import functools
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlmodel import SQLModel

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.models.registry import register_models
from backend.tests.contracts.access.production_sources import (
    BACKEND_ROOT,
    REPO_ROOT,
    production_python_files,
)

pytestmark = pytest.mark.contract

#: Compaction folds a merged member into base; it is the one allowed relabel.
COMPACTION_MODULES = frozenset(
    {
        "backend/modules/project_branches/compaction.py",
        "backend/modules/project_branches/compaction_batches.py",
        "backend/modules/project_branches/compaction_member.py",
    }
)
#: A dynamic table name (an f-string placeholder) could be any table.
DYNAMIC = "{}"
#: Relabels whose table the scanner cannot resolve, with why none is layered.
DYNAMIC_SITES = {
    "backend/modules/project_branches/merge_children.py": (
        1,
        "children of a promoted resource (child_specs); every one is RELABEL_AT_MERGE "
        "(merge_children)",
    ),
    "backend/modules/project_branches/merge_annotations.py": (
        1,
        "annotation tables (ANNOTATION_TABLES); every one is RELABEL_AT_MERGE "
        "(test_merge_in_place_tables_contract)",
    ),
    "backend/scripts/repairs/relabel_unbranched_rows_to_main.py": (
        1,
        "UNBRANCHED_PLANE_TABLES only (_checked); none is branch-scoped, so none is layered "
        "(test_merge_in_place_tables_contract)",
    ),
}
_UPDATE = re.compile(
    r"\bUPDATE\s+(?:ONLY\s+)?(?P<table>\{\}|\w+)(?:\s+(?:AS\s+)?(?!SET\b)\w+)?\s+SET\b"
    r"(?P<assignments>.*?)(?=\bFROM\b|\bWHERE\b|\bRETURNING\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
_TO_MAIN = re.compile(r"\bproject_branch_id\s*=\s*NULL\b", re.IGNORECASE)


def _text(node: ast.AST) -> str | None:
    """A string literal, f-string (placeholders as ``{}``) or ``+`` concatenation."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) else DYNAMIC for part in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def relabelled_tables(sql: str) -> list[str]:
    """Tables an SQL text relabels to Main (``{}`` for a dynamic table)."""

    return [
        match.group("table")
        for match in _UPDATE.finditer(sql)
        if _TO_MAIN.search(match.group("assignments"))
    ]


@functools.cache
def _tables_by_model() -> dict[str, str]:
    register_models()
    return {
        mapper.class_.__name__: mapper.local_table.name
        for mapper in SQLModel._sa_registry.mappers  # type: ignore[attr-defined]
        if getattr(mapper, "local_table", None) is not None
    }


def _model_table(node: ast.AST) -> str:
    return _tables_by_model().get(node.id, DYNAMIC) if isinstance(node, ast.Name) else DYNAMIC


def _bound_tables(tree: ast.AST) -> dict[str, set[str]]:
    """Tables a name can stand for: ``x = metadata.tables["t"]``, ``for m in (A, B)``."""

    bound: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Subscript)
            and isinstance(node.value.value, ast.Attribute)
            and node.value.value.attr == "tables"
            and isinstance(node.value.slice, ast.Constant)
        ):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bound.setdefault(target.id, set()).add(str(node.value.slice.value))
        elif (
            isinstance(node, ast.For)
            and isinstance(node.target, ast.Name)
            and isinstance(node.iter, (ast.Tuple, ast.List))
        ):
            bound.setdefault(node.target.id, set()).update(
                _model_table(element) for element in node.iter.elts
            )
    return bound


def _orm_relabels(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """``update(Model)...values(project_branch_id=None)`` chains, by model table."""

    bound = _bound_tables(tree)
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "values"
            and any(
                keyword.arg == "project_branch_id"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is None
                for keyword in node.keywords
            )
        ):
            continue
        for inner in ast.walk(node.func.value):
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Name)
                and inner.func.id == "update"
                and inner.args
            ):
                target = inner.args[0]
                tables = {_model_table(target)} - {DYNAMIC}
                if not tables and isinstance(target, ast.Name):
                    tables = bound.get(target.id, {DYNAMIC})
                for table in tables or {DYNAMIC}:
                    yield node.lineno, table


def scan_source(source: str) -> list[tuple[int, str]]:
    """``(line, table)`` for every relabel of a layered (or unknown) table to Main."""

    tree = ast.parse(source)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        # Only whole literals: the parts of an f-string or a concatenation are
        # visited again on their own and would be read out of context.
        text = _text(node) if isinstance(node, (ast.JoinedStr, ast.BinOp)) else None
        if text is None and isinstance(node, ast.Constant):
            text = _text(node)
        if text is None:
            continue
        found.extend(
            (getattr(node, "lineno", 0), table)
            for table in relabelled_tables(text)
            if table == DYNAMIC or table in LAYERED_TABLES
        )
    found.extend(
        (line, table)
        for line, table in _orm_relabels(tree)
        if table == DYNAMIC or table in LAYERED_TABLES
    )
    return sorted(set(found))


def _sources() -> list[Path]:
    scripts = sorted((BACKEND_ROOT / "scripts").rglob("*.py"))
    return [*production_python_files(), *scripts]


def test_no_merge_relabels_layered_rows_to_main() -> None:
    violations = []
    for path in _sources():
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in COMPACTION_MODULES:
            continue
        found = scan_source(path.read_text())
        dynamic = [line for line, table in found if table == DYNAMIC]
        allowed, _reason = DYNAMIC_SITES.get(relative, (0, ""))
        if len(dynamic) != allowed:
            violations.append(
                f"{relative}: {len(dynamic)} relabels of an unresolved table at lines "
                f"{dynamic}; DYNAMIC_SITES allows {allowed}"
            )
        for line, table in found:
            if table != DYNAMIC:
                violations.append(f"{relative}:{line} relabels {table} to Main")
    assert not violations, (
        "a merge makes layered rows Main by membership; only compaction relabels them "
        "(docs/architecture/project-branch-layered-main.md):\n" + "\n".join(violations)
    )


@pytest.mark.parametrize(
    "source",
    [
        'text("UPDATE entities SET project_branch_id = NULL WHERE id = :id")',
        'text("UPDATE ontology_property_values AS row SET project_branch_id = NULL "\n'
        '     "FROM accepted WHERE row.entity_id = accepted.id")',
        'text(f"UPDATE {table} target SET project_branch_id = NULL WHERE target.id = :id")',
        'text("UPDATE asset_edges AS edge " + "SET project_branch_id = NULL WHERE true")',
        "session.exec(update(Entity).where(Entity.id == row_id).values(project_branch_id=None))",
        "for model in (DataTable, EntityProfile):\n"
        "    session.exec(update(model).values(project_branch_id=None))",
        'facts = SQLModel.metadata.tables["entity_embeddings"]\n'
        "session.execute(update(facts).values(project_branch_id=None))",
    ],
)
def test_the_scanner_catches_each_spelling_of_a_relabel(source: str) -> None:
    assert scan_source(source), source


@pytest.mark.parametrize(
    "source",
    [
        # Relabel-at-merge tables are promoted per change, bounded by the commit.
        'text("UPDATE ontology_projection_runs run SET project_branch_id = NULL WHERE true")',
        # Moving rows to another branch is not a merge to Main.
        'text("UPDATE entities SET project_branch_id = :residual WHERE id = :id")',
        "session.exec(update(DataTable).values(project_branch_id=None))",
    ],
)
def test_the_scanner_leaves_other_statements_alone(source: str) -> None:
    assert scan_source(source) == [], source
