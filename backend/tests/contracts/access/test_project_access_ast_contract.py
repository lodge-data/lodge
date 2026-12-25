"""AST guards for project-role access drift.

Runtime access tests prove representative routes. These AST guards protect
the architectural seam that creates many project-scoped surfaces at once:
workspace routers and registry resolvers must use the effective project-role
model, not owner-only helpers.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_ROOT = REPO_ROOT / "backend"
FORBIDDEN_OWNER_ONLY_HELPER = "get_project_for_owner_access"
LOW_LEVEL_PROJECT_ACCESS_FILE = BACKEND_ROOT / "core" / "auth" / "project_access.py"
PRODUCTION_ROOTS = (
    BACKEND_ROOT / "api",
    BACKEND_ROOT / "core",
    BACKEND_ROOT / "modules",
)


def _workspace_surface_files() -> list[Path]:
    files: set[Path] = set((BACKEND_ROOT / "core" / "registry").rglob("*.py"))
    files.update((BACKEND_ROOT / "core" / "agent").glob("*workspace*.py"))
    files.update((BACKEND_ROOT / "api").glob("*workspace*.py"))
    files.add(BACKEND_ROOT / "api" / "workspace_snapshots.py")
    files.add(BACKEND_ROOT / "api" / "workspace_materialization.py")
    return sorted(path for path in files if path.exists())


def _production_files() -> list[Path]:
    files: list[Path] = []
    for root in PRODUCTION_ROOTS:
        files.extend(
            path
            for path in sorted(root.rglob("*.py"))
            if "__pycache__" not in path.parts and path != LOW_LEVEL_PROJECT_ACCESS_FILE
        )
    return files


class _ForbiddenOwnerAccessVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.violations: list[tuple[int, str]] = []

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == FORBIDDEN_OWNER_ONLY_HELPER:
                self.violations.append((node.lineno, f"imports {FORBIDDEN_OWNER_ONLY_HELPER}"))
        self.generic_visit(node)


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_current_user_id_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "user_id":
        return isinstance(node.value, ast.Name) and node.value.id in {"user", "auth_user"}
    if isinstance(node, ast.Call):
        return any(_is_current_user_id_expr(arg) for arg in node.args)
    return False


class _ForbiddenOwnerFilterVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.violations: list[tuple[int, str]] = []

    def visit_Compare(self, node: ast.Compare) -> None:
        operands = [node.left, *node.comparators]
        has_owner_id = any(
            isinstance(operand, ast.Attribute) and operand.attr == "owner_id"
            for operand in operands
        )
        has_current_user_id = any(_is_current_user_id_expr(operand) for operand in operands)
        if has_owner_id and has_current_user_id:
            self.violations.append(
                (
                    node.lineno,
                    "filters project access by owner_id instead of visible_project_ids/"
                    "verify_project_access",
                )
            )
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == FORBIDDEN_OWNER_ONLY_HELPER:
            self.violations.append((node.lineno, f"references {FORBIDDEN_OWNER_ONLY_HELPER}"))
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr == FORBIDDEN_OWNER_ONLY_HELPER:
            self.violations.append((node.lineno, f"references {FORBIDDEN_OWNER_ONLY_HELPER}"))
        self.generic_visit(node)


def test_workspace_surfaces_do_not_use_owner_only_project_access() -> None:
    """Workspace read surfaces must honor direct and group project roles."""
    failures: list[str] = []
    for path in _workspace_surface_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        visitor = _ForbiddenOwnerAccessVisitor()
        visitor.visit(tree)
        for lineno, detail in visitor.violations:
            rel = path.relative_to(REPO_ROOT)
            failures.append(f"{rel}:{lineno} {detail}")

    assert not failures, (
        "Workspace surfaces must use effective project roles. "
        "Owner-only access makes legitimate viewers/editors see false 404s:\n" + "\n".join(failures)
    )


def test_project_access_surfaces_do_not_use_owner_only_helper() -> None:
    """Production surfaces must use effective roles, not owner-only access."""
    failures: list[str] = []
    for path in _production_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        visitor = _ForbiddenOwnerAccessVisitor()
        visitor.visit(tree)
        for lineno, detail in visitor.violations:
            rel = path.relative_to(REPO_ROOT)
            failures.append(f"{rel}:{lineno} {detail}")

    assert not failures, (
        "Project access must flow through verify_project_access, "
        "verify_project_role, visible_project_ids, or effective_role. "
        "Do not call owner-only project helpers outside the low-level "
        "project-access implementation:\n" + "\n".join(failures)
    )


def test_api_routes_do_not_handroll_owner_only_project_filters() -> None:
    """User-facing project listings must include direct and group grants."""
    failures: list[str] = []
    for path in sorted((BACKEND_ROOT / "api").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        visitor = _ForbiddenOwnerFilterVisitor()
        visitor.visit(tree)
        for lineno, detail in visitor.violations:
            rel = path.relative_to(REPO_ROOT)
            failures.append(f"{rel}:{lineno} {detail}")

    assert not failures, (
        "API routes must not handroll current-user project visibility with "
        "Project.owner_id. Use visible_project_ids for listings and "
        "verify_project_access/verify_project_role for scoped reads/writes:\n" + "\n".join(failures)
    )
