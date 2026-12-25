"""FastAPI surface inventory drift guards.

Every API route is a trust-boundary surface. This contract keeps a complete
endpoint-by-endpoint proof artifact in ``api_surface_inventory.json`` and makes
new routes fail until a human declares their semantic requirements.

This file intentionally does not infer requirements from helper names. Focused
no-bypass contracts own helper enforcement for access, project policy, domain
events, and other front doors. This contract owns the route inventory and the
reviewed architectural posture for each endpoint.
"""

from __future__ import annotations

import ast
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
API_ROOT = REPO_ROOT / "backend" / "api"
SNAPSHOT_PATH = Path(__file__).with_name("api_surface_inventory.json")
ROUTE_METHODS = {"delete", "get", "patch", "post", "put"}

sys.path.insert(0, str(Path(__file__).parent))
from api_surface_boundary_helpers import (  # noqa: E402
    BOUNDARY_HELPER_SPECS,
    PROOFED_REQUIREMENTS,
    REQUIREMENT_HELPERS,
    SURFACE_REQUIREMENTS,
)


@dataclass(frozen=True)
class RouteSurface:
    key: str
    module: str
    function: str
    method: str
    path: str
    line: int


def _route_decorators(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[str, str]]:
    routes: list[tuple[str, str]] = []
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        if not isinstance(decorator.func, ast.Attribute):
            continue
        method = decorator.func.attr
        if method not in ROUTE_METHODS:
            continue
        path = ""
        if decorator.args and isinstance(decorator.args[0], ast.Constant):
            value = decorator.args[0].value
            if isinstance(value, str):
                path = value
        routes.append((method, path))
    return routes


def _discover_route_surfaces() -> dict[str, RouteSurface]:
    surfaces: dict[str, RouteSurface] = {}
    for path in sorted(API_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        module = str(path.relative_to(REPO_ROOT))
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            for method, route_path in _route_decorators(node):
                key = f"{module}:{node.name}:{method}:{route_path}"
                surfaces[key] = RouteSurface(
                    key=key,
                    module=module,
                    function=node.name,
                    method=method,
                    path=route_path,
                    line=node.lineno,
                )
    return surfaces


def _load_snapshot() -> dict[str, Any]:
    return json.loads(SNAPSHOT_PATH.read_text())


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _called_names(node: ast.AST) -> set[str]:
    return {
        name
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        for name in [_call_name(child.func)]
        if name is not None
    }


def _dependency_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names: set[str] = set()
    for default in [*node.args.defaults, *node.args.kw_defaults]:
        if not isinstance(default, ast.Call):
            continue
        if _call_name(default.func) != "Depends" or not default.args:
            continue
        dependency = _call_name(default.args[0])
        if dependency is not None:
            names.add(dependency)
    return names


def _route_function_nodes() -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    nodes: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for path in sorted(API_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        module = str(path.relative_to(REPO_ROOT))
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            for method, route_path in _route_decorators(node):
                key = f"{module}:{node.name}:{method}:{route_path}"
                nodes[key] = node
    return nodes


def _route_boundary_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    return _called_names(node) | _dependency_names(node) | {arg.arg for arg in node.args.args}


def _function_node(
    module: str,
    function_name: str,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    path = REPO_ROOT / module
    if not path.exists():
        return None
    tree = ast.parse(path.read_text(), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            return node
    return None


def test_api_surface_inventory_matches_route_decorators() -> None:
    discovered = _discover_route_surfaces()
    snapshot = _load_snapshot()

    missing = sorted(set(discovered) - set(snapshot))
    stale = sorted(set(snapshot) - set(discovered))

    assert not missing, (
        "Every FastAPI route must be added to "
        "backend/tests/contracts/architecture/api_surface_inventory.json "
        "with reviewed architectural requirements:\n" + "\n".join(missing)
    )
    assert not stale, (
        "Remove stale FastAPI route inventory entries:\n" + "\n".join(stale)
    )


def test_api_surface_inventory_metadata_matches_code() -> None:
    discovered = _discover_route_surfaces()
    snapshot = _load_snapshot()
    failures: list[str] = []

    for key, surface in discovered.items():
        declared = snapshot[key]
        actual = {
            "module": surface.module,
            "function": surface.function,
            "method": surface.method,
            "path": surface.path,
            "line": surface.line,
        }
        for field, value in actual.items():
            if declared.get(field) != value:
                failures.append(
                    f"{key} declares {field}={declared.get(field)!r}, expected {value!r}"
                )

    assert not failures, "\n".join(failures)


def test_api_surface_inventory_exemptions_have_reasons() -> None:
    snapshot = _load_snapshot()
    failures = [
        key
        for key, entry in snapshot.items()
        if not entry.get("requirements") and not entry.get("exemption")
    ]

    assert not failures, (
        "Routes without architectural requirements need an exemption reason:\n"
        + "\n".join(sorted(failures))
    )


def test_cross_tenant_operational_admin_routes_require_system_admin() -> None:
    nodes = _route_function_nodes()
    # The asset-health summary and exceptions and the storage footprint are
    # tenant-scoped (tenant.asset.manage, confined to the caller's tenant), so
    # they are not listed here; the deployment-wide compute-run routes are.
    route_keys = {
        (
            "backend/api/admin/data_assets/health.py:get_latest_asset_health_compute_run"
            ":get:/asset-health/compute-runs/latest"
        ),
        "backend/api/admin/data_assets/health.py:queue_asset_health_compute_run:post:/asset-health/compute-runs",
        (
            "backend/api/admin/data_assets/health.py:cancel_asset_health_compute_run"
            ":post:/asset-health/compute-runs/{run_id}/cancel"
        ),
        "backend/api/admin/data_assets/transforms_usage.py:get_project_transform_usage:get:/usage",
        "backend/api/foundry_web_corpus/__init__.py:list_web_corpora:get:",
        "backend/api/foundry_web_corpus/__init__.py:get_web_corpus:get:/{corpus_id}",
    }

    failures = [
        route_key
        for route_key in sorted(route_keys)
        if "require_system_admin" not in _route_boundary_names(nodes[route_key])
        and "require_foundry_operator" not in _route_boundary_names(nodes[route_key])
    ]

    assert not failures, (
        "Cross-tenant operational admin routes must use require_system_admin "
        "or a stricter wrapper:\n" + "\n".join(failures)
    )


def test_api_surface_inventory_has_review_rationales() -> None:
    snapshot = _load_snapshot()
    failures = [
        key
        for key, entry in snapshot.items()
        if not isinstance(entry.get("review_rationale"), str)
        or not entry["review_rationale"].strip()
    ]

    assert not failures, (
        "Every route inventory entry needs a human review rationale:\n"
        + "\n".join(sorted(failures))
    )


def test_api_surface_inventory_uses_known_requirement_names() -> None:
    snapshot = _load_snapshot()
    failures: list[str] = []

    for key, entry in snapshot.items():
        unknown = sorted(set(entry.get("requirements", [])) - SURFACE_REQUIREMENTS)
        if unknown:
            failures.append(f"{key}: {unknown}")

    assert not failures, (
        "API surface inventory requirements must use known requirement names:\n"
        + "\n".join(failures)
    )


def test_boundary_helper_registry_specs_are_valid() -> None:
    failures: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for spec in BOUNDARY_HELPER_SPECS:
        key = (spec.requirement, spec.module, spec.name)
        if key in seen:
            failures.append(
                f"{spec.requirement}:{spec.module}:{spec.name} is registered twice"
            )
        seen.add(key)
        if spec.requirement not in SURFACE_REQUIREMENTS:
            failures.append(f"{spec.name}: unknown requirement {spec.requirement}")
        if not spec.rationale.strip():
            failures.append(f"{spec.requirement}:{spec.name} has no rationale")
        if spec.name not in REQUIREMENT_HELPERS.get(spec.requirement, set()):
            failures.append(f"{spec.requirement}:{spec.name} is not exposed as a proof helper")
        node = _function_node(spec.module, spec.name)
        if node is None:
            failures.append(f"{spec.requirement}:{spec.name} missing function in {spec.module}")
            continue
        calls = _called_names(node)
        missing_calls = sorted(spec.required_calls - calls)
        if missing_calls:
            failures.append(
                f"{spec.requirement}:{spec.name} missing required implementation calls "
                f"{missing_calls}"
            )

    assert not failures, (
        "Boundary helper specs must point at real helper implementations and "
        "prove their lower-level gates:\n" + "\n".join(failures)
    )


def test_requirements_declare_explicit_proof_helpers() -> None:
    snapshot = _load_snapshot()
    failures = []
    for key, entry in snapshot.items():
        requirements = set(entry.get("requirements", [])) & PROOFED_REQUIREMENTS
        proof_helpers = entry.get("proof_helpers", {})
        for requirement in sorted(requirements):
            helpers = proof_helpers.get(requirement)
            if not isinstance(helpers, list) or not helpers or not all(
                isinstance(helper, str) and helper for helper in helpers
            ):
                failures.append(f"{key}: {requirement}")

    assert not failures, (
        "Boundary requirements must declare explicit proof_helpers in "
        "api_surface_inventory.json:\n" + "\n".join(failures)
    )


def test_declared_proof_helpers_are_used_at_route_boundary() -> None:
    snapshot = _load_snapshot()
    routes = _route_function_nodes()
    failures = []
    for key, entry in snapshot.items():
        boundary_names = _route_boundary_names(routes[key])
        for requirement, helpers in entry.get("proof_helpers", {}).items():
            if requirement not in PROOFED_REQUIREMENTS:
                failures.append(f"{key}: unknown proof helper requirement {requirement}")
                continue
            for helper in helpers:
                if helper not in boundary_names:
                    failures.append(f"{key}: {requirement} declares unused helper {helper}")

    assert not failures, (
        "Declared proof_helpers must be used directly by the route function, "
        "its dependency list, or its boundary parameters:\n" + "\n".join(failures)
    )


def test_declared_front_door_helpers_are_known_blessed_helpers() -> None:
    snapshot = _load_snapshot()
    failures = []
    for key, entry in snapshot.items():
        for requirement, helpers in entry.get("proof_helpers", {}).items():
            blessed = REQUIREMENT_HELPERS[requirement]
            for helper in helpers:
                if helper.startswith("_") or helper in {"admin", "user", "_user"}:
                    continue
                if helper not in blessed:
                    failures.append(f"{key}: {requirement} helper {helper}")

    assert not failures, (
        "Public proof helpers must be blessed helper names. Local wrapper "
        "helpers are allowed only when explicitly named with a leading "
        "underscore and reviewed in the route rationale:\n" + "\n".join(failures)
    )
