"""Ratchet: Python code does not decide Main ownership by reading a raw branch label.

A merge makes a branch's rows of the layered tables (``LAYERED_TABLES``) Main
by membership: they keep ``project_branch_id = <branch>`` and Main reads them
through ``project_main_members`` (docs/architecture/project-branch-layered-main.md). So
``row.project_branch_id is None`` no longer means "Main owns this row", and
``a.project_branch_id != run.project_branch_id`` calls two Main rows foreign.
Code that spells either hides merged Main data, rejects it as another branch's,
or stamps new rows with a merged branch's label.

``test_branch_visibility_contract`` counts hand-written SQL. This contract covers
the Python side, found by AST rather than by regex so formatting cannot hide a
check:

- a branch label compared with ``None`` (``is``, ``==``, ``in {None, ...}``);
- a row's branch label compared with another value (``==``, ``!=``, ``in``);
- ``.is_distinct_from`` / ``.is_not_distinct_from`` on a branch-label column;
- ``row.project_branch_id or fallback``.

Use ``is_main_owned``, ``is_owned_by``, ``owner_of``/``owner_of_label`` or the
clause builders in ``backend.core.ontology.branch_visibility``. A check that
does not decide ownership of a layered-table row (a request's scope, a run, a
queue message, a non-layered asset) goes in the allowlist with its reason.
"""

from __future__ import annotations

import ast
import functools
from collections import Counter
from pathlib import Path

import pytest

from backend.tests.contracts.access.production_sources import (
    REPO_ROOT,
    production_python_files,
)

pytestmark = pytest.mark.contract

ALLOWLIST_PATH = Path(__file__).parent / "python_branch_ownership_allowlist.txt"
LABEL = "project_branch_id"
SEPARATOR = " :: "

#: Files that own the rule, and merge internals that read labels on purpose.
EXEMPT_PREFIXES = (
    "backend/core/ontology/branch_visibility.py",
    "backend/modules/project_branches/",
)


def _unwrap(node: ast.AST) -> ast.AST:
    """``col(x)`` and ``cast(..., x)`` read the same label as ``x``."""

    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args:
        if node.func.id == "col":
            return node.args[0]
        if node.func.id == "cast" and len(node.args) == 2:
            return node.args[1]
    return node


def _label_kind(node: ast.AST) -> str | None:
    """``"row"`` for a label read off a row, ``"name"`` for a bare scope variable."""

    node = _unwrap(node)
    if isinstance(node, ast.Attribute) and node.attr == LABEL:
        return "row"
    if isinstance(node, ast.Name) and node.id == LABEL:
        return "name"
    if isinstance(node, ast.Call):
        func = node.func
        if (
            isinstance(func, ast.Name)
            and func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == LABEL
        ):
            return "row"
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "get"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == LABEL
        ):
            return "row"
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.slice, ast.Constant)
        and node.slice.value == LABEL
    ):
        return "row"
    return None


def _is_none(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _holds_none(node: ast.AST) -> bool:
    return isinstance(node, (ast.Set, ast.Tuple, ast.List)) and any(
        _is_none(item) for item in node.elts
    )


def label_checks(source: str) -> list[str]:
    """Every hand-written ownership check in ``source``, as normalized source."""

    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare):
            operands = [node.left, *node.comparators]
            for index, op in enumerate(node.ops):
                left, right = operands[index], operands[index + 1]
                kinds = {_label_kind(left), _label_kind(right)} - {None}
                if not kinds:
                    continue
                against_none = (
                    isinstance(op, (ast.Is, ast.IsNot, ast.Eq, ast.NotEq))
                    and (_is_none(left) or _is_none(right))
                ) or (isinstance(op, (ast.In, ast.NotIn)) and _holds_none(right))
                row_equality = "row" in kinds and isinstance(
                    op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)
                )
                if against_none or row_equality:
                    pair = ast.Compare(left=left, ops=[op], comparators=[right])
                    found.append(ast.unparse(pair))
        elif isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr in {"is_distinct_from", "is_not_distinct_from"}
                and (
                    _label_kind(func.value) is not None
                    or any(_label_kind(arg) == "row" for arg in node.args)
                )
            ):
                found.append(ast.unparse(node))
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            if _label_kind(node.values[0]) == "row":
                found.append(ast.unparse(node))
    return [" ".join(check.split()) for check in found]


@functools.cache
def _found() -> Counter[tuple[str, str]]:
    found: Counter[tuple[str, str]] = Counter()
    for path in production_python_files():
        relative = str(path.relative_to(REPO_ROOT))
        if relative.startswith(EXEMPT_PREFIXES):
            continue
        source = path.read_text(encoding="utf-8")
        if LABEL not in source:
            continue
        for check in label_checks(source):
            found[(relative, check)] += 1
    return found


@functools.cache
def _allowlist() -> tuple[Counter[tuple[str, str]], tuple[str, ...]]:
    allowed: Counter[tuple[str, str]] = Counter()
    malformed: list[str] = []
    for number, raw in enumerate(ALLOWLIST_PATH.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(SEPARATOR)
        if len(parts) != 3 or not all(part.strip() for part in parts):
            malformed.append(f"{ALLOWLIST_PATH.name}:{number}: {raw!r}")
            continue
        path, check, _reason = (part.strip() for part in parts)
        allowed[(path, check)] += 1
    return allowed, tuple(malformed)


def test_every_allowlist_entry_names_a_reason() -> None:
    _allowed, malformed = _allowlist()
    assert not malformed, (
        "Each allowlist line is '<path> :: <check> :: <why it is not a Main-ownership "
        f"decision on a layered row>': {list(malformed)}"
    )


def test_no_unreviewed_python_branch_label_checks() -> None:
    allowed, _malformed = _allowlist()
    new = _found() - allowed
    assert not new, (
        "These checks read project_branch_id to decide ownership. A merged branch's "
        "rows keep its label but are Main's, so use is_main_owned / is_owned_by / "
        "owner_of / owner_of_label or the clause builders in "
        "backend.core.ontology.branch_visibility. If the value is not a layered-table "
        f"row's label, allowlist it in {ALLOWLIST_PATH.name} with the reason: "
        + "".join(f"\n  {path} :: {check}" for (path, check) in sorted(new.elements()))
    )


def test_allowlist_has_no_stale_entries() -> None:
    allowed, _malformed = _allowlist()
    stale = allowed - _found()
    assert not stale, f"Remove these entries from {ALLOWLIST_PATH.name}: " + "".join(
        f"\n  {path} :: {check}" for (path, check) in sorted(stale.elements())
    )


@pytest.mark.parametrize(
    "source",
    [
        "if row.project_branch_id is None: pass",
        "if project_branch_id is not None: pass",
        "x = col(Entity.project_branch_id) == None",
        'x = getattr(row, "project_branch_id") == scope',
        'x = getattr(row, "project_branch_id", None) != scope',
        'x = values[0]["project_branch_id"] is not None',
        'x = value.get("project_branch_id") is None',
        "x = entity.project_branch_id != run.project_branch_id",
        "x = col(Entity.project_branch_id) == run.project_branch_id",
        "x = profile.project_branch_id in {branch_id, None}",
        "x = entity.project_branch_id not in allowed",
        "x = col(Model.project_branch_id).is_not_distinct_from(mapping.project_branch_id)",
        "x = entity.project_branch_id or current_project_branch_id()",
    ],
)
def test_detects_each_hand_written_form(source: str) -> None:
    assert label_checks(source)


@pytest.mark.parametrize(
    "source",
    [
        "x = is_main_owned(row, session)",
        "x = is_owned_by(entity, run.project_branch_id, session)",
        "x = owner_of(entity, session) or current_project_branch_id()",
        "x = owned_by_clause(Entity, mapping.project_branch_id)",
        "x = project_branch_id == selected_branch_id",
        "x = row.project_id == project_id",
    ],
)
def test_ignores_the_blessed_helpers_and_plain_scope_values(source: str) -> None:
    assert not label_checks(source)
