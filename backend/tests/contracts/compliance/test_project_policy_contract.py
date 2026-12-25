"""Project-policy centralization drift guards.

Project compliance gates are safety-critical. API routes, agent tools, modules,
and workers should not call FERPA/export/IRB primitives directly; they must go
through ``backend.core.policies.project_policy`` or the HTTP compatibility wrappers in
``backend.core.policies.compliance_gates`` so enforcement stays registry-driven.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from backend.core.policies.project_policy import PROJECT_POLICY_REGISTRY, ProjectPolicyOperation

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
PRODUCTION_ROOTS = (
    REPO_ROOT / "backend" / "api",
    REPO_ROOT / "backend" / "core",
    REPO_ROOT / "backend" / "modules",
    REPO_ROOT / "backend" / "workers",
)
ALLOWED_LOW_LEVEL_PATHS = {
    REPO_ROOT / "backend" / "core" / "policies" / "project_policy.py",
    REPO_ROOT / "backend" / "modules" / "compliance" / "export_controls.py",
    REPO_ROOT / "backend" / "modules" / "compliance" / "ferpa.py",
    REPO_ROOT / "backend" / "modules" / "compliance" / "irb.py",
}
LOW_LEVEL_POLICY_CALLS = {
    "assert_export_controls_cleared",
    "assert_protocol_active",
    "record_disclosure",
}
POLICY_FRONT_DOOR_CALLS = {
    "enforce_project_policy",
    "record_project_disclosure",
    "verify_project_export_controls",
    "verify_project_irb_active",
}


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _python_paths() -> list[Path]:
    paths: list[Path] = []
    for root in PRODUCTION_ROOTS:
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" not in path.parts:
                paths.append(path)
    return paths


def test_every_project_policy_operation_is_registered() -> None:
    assert set(PROJECT_POLICY_REGISTRY) == set(ProjectPolicyOperation)


def test_low_level_compliance_primitives_are_only_called_by_project_policy() -> None:
    failures: list[str] = []
    for path in _python_paths():
        if path in ALLOWED_LOW_LEVEL_PATHS:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node.func)
            if name in LOW_LEVEL_POLICY_CALLS:
                failures.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} {name}")

    assert not failures, (
        "Project compliance gates must flow through backend.core.policies.project_policy "
        "or backend.core.policies.compliance_gates, not directly through low-level "
        "FERPA/export/IRB helpers:\n" + "\n".join(failures)
    )


def _operation_keyword(node: ast.Call) -> ast.AST | None:
    for keyword in node.keywords:
        if keyword.arg == "operation":
            return keyword.value
    return None


def _is_project_policy_operation(value: ast.AST) -> bool:
    if isinstance(value, ast.IfExp):
        return _is_project_policy_operation(value.body) and _is_project_policy_operation(
            value.orelse
        )
    return (
        isinstance(value, ast.Attribute)
        and isinstance(value.value, ast.Name)
        and value.value.id == "ProjectPolicyOperation"
    )


def test_every_project_policy_call_declares_operation_enum() -> None:
    failures: list[str] = []
    allowed_paths = {
        REPO_ROOT / "backend" / "core" / "policies" / "compliance_gates.py",
        REPO_ROOT / "backend" / "core" / "policies" / "project_policy.py",
    }
    for path in _python_paths():
        if path in allowed_paths:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node.func)
            if name not in POLICY_FRONT_DOOR_CALLS:
                continue
            operation = _operation_keyword(node)
            if operation is None or not _is_project_policy_operation(operation):
                failures.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} {name}")

    assert not failures, (
        "Every project-policy call site must declare an explicit "
        "ProjectPolicyOperation enum value so reviewers can see the protected "
        "operation at the call site:\n" + "\n".join(failures)
    )
