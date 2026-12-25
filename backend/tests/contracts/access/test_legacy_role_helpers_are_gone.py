"""The role-ranking helpers must stay deleted, and the survivors must only shrink.

``verify_project_role`` ranked ``viewer < editor < admin`` and was the front door
for 150 gates. All 150 migrated to :func:`verify_project_capability`, so the
function was deleted -- and deleting it is only worth anything if it stays
deleted. A reintroduced rank comparison would not fail any other contract in this
directory: the population lock scores gates it recognises, and a helper nobody
has migrated yet is invisible to the capability-literal contract.

The second half is the ratchet. Several rank-based helpers are still live and are
being removed in order; listing them here makes the remaining work visible and
makes each removal a one-line, reviewable diff instead of a silent absence. The
list may only shrink. Adding to it means someone reintroduced ranking.
"""

from __future__ import annotations

import ast
import pathlib

# Deleted. Each name here must not be defined or imported by production code.
REMOVED_ROLE_HELPERS = frozenset(
    {"verify_project_role", "ROLE_RANK", "capabilities_for_caller_role", "effective_role"}
)

# Still live, being removed in order. SHRINK ONLY. Empty now.
#
# effective_role narrowed a capability set back to the strongest built-in role
# name. Its last authorization use was ``verify_project_access``'s membership
# test, which asked whether that narrowing was None -- so a tenant-authored role
# holding project.read but not every viewer capability read as having no access
# at all. Access now means the resolved grant includes project.read, and the
# projects wire label comes from ``ProjectAuthz.public_label``.
#
# ROLE_RANK is gone: every comparison became a capability subset test, which is
# the same answer for built-ins because their sets form a chain -- and unlike an
# integer it keeps meaning something once a custom role can be granted.
LEGACY_ROLE_HELPERS_STILL_PRESENT: frozenset[str] = frozenset()

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_BACKEND = _REPO_ROOT / "backend"
_SKIP_DIRS = {"tests", "__pycache__", ".venv", "node_modules"}


def _production_python_files() -> list[pathlib.Path]:
    out: list[pathlib.Path] = []
    for path in _BACKEND.rglob("*.py"):
        if any(part in _SKIP_DIRS for part in path.relative_to(_REPO_ROOT).parts):
            continue
        out.append(path)
    assert out, "found no production python files; the walk is wrong"
    return out


def _definitions_and_imports(path: pathlib.Path) -> set[str]:
    """Every name this module DEFINES or IMPORTS.

    Deliberately not a substring grep: the names appear legitimately in prose
    explaining what was removed and why, and a grep would make the contract
    unfixable without deleting the explanation.
    """
    names: set[str] = set()
    tree = ast.parse(path.read_text())
    # A class-body annotation is a model FIELD, not a helper: the access report's
    # wire schema has always carried an ``effective_role`` label.
    fields = {
        id(stmt)
        for cls in ast.walk(tree)
        if isinstance(cls, ast.ClassDef)
        for stmt in cls.body
        if isinstance(stmt, ast.AnnAssign)
    }
    for node in ast.walk(tree):
        if id(node) in fields:
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def test_removed_role_helpers_are_not_defined_or_imported() -> None:
    offenders: list[str] = []
    for path in _production_python_files():
        found = _definitions_and_imports(path) & REMOVED_ROLE_HELPERS
        for name in sorted(found):
            offenders.append(f"{path.relative_to(_REPO_ROOT)}: {name}")
    assert not offenders, (
        "These names were deleted when the last role gate migrated to "
        "verify_project_capability, and something has brought them back. A rank "
        "comparison reintroduced here fails no other contract in this directory: "
        f"{offenders}"
    )


def test_removed_role_helpers_are_not_called() -> None:
    """A call would mean the name is resolved some way the import walk missed."""
    offenders: list[str] = []
    for path in _production_python_files():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name in REMOVED_ROLE_HELPERS:
                offenders.append(f"{path.relative_to(_REPO_ROOT)}:{node.lineno}: {name}()")
    assert not offenders, f"Calls to a deleted role-ranking helper: {offenders}"


def test_the_survivor_list_only_shrinks() -> None:
    """Every listed helper must still exist; a stale entry stops the list biting."""
    defined: set[str] = set()
    for path in _production_python_files():
        defined |= _definitions_and_imports(path)
    stale = sorted(LEGACY_ROLE_HELPERS_STILL_PRESENT - defined)
    assert not stale, (
        "These are listed as still present but production code no longer defines "
        f"them. Remove them from LEGACY_ROLE_HELPERS_STILL_PRESENT to lock the "
        f"progress in, and add them to REMOVED_ROLE_HELPERS: {stale}"
    )


def test_the_two_lists_are_disjoint() -> None:
    overlap = sorted(REMOVED_ROLE_HELPERS & LEGACY_ROLE_HELPERS_STILL_PRESENT)
    assert not overlap, f"A helper cannot be both removed and still present: {overlap}"
