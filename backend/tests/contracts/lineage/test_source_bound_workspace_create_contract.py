"""Sacred contract for source-bound workspace create lineage.

Creating a workspace from a concrete upstream source is a provenance write, not
an observability best effort. These route handlers must commit the workspace
and its required source edge atomically, using the verified project's tenant,
so the public lineage graph can see the edge immediately after a 201 response.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

from backend.modules.lineage.capabilities import LineageSurfaceKind
from backend.modules.lineage.emitter_manifest import (
    LINEAGE_EMITTER_MANIFEST,
    EmitterCallKind,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]


@dataclass(frozen=True)
class SourceBoundWorkspaceCreateSite:
    path: str
    function_name: str
    workspace_model_name: str


SOURCE_BOUND_WORKSPACE_CREATE_SITES = (
    SourceBoundWorkspaceCreateSite(
        path="backend/api/spreadsheet_workspace/crud/create.py",
        function_name="create_spreadsheet_workspace",
        workspace_model_name="SpreadsheetWorkspace",
    ),
    SourceBoundWorkspaceCreateSite(
        path="backend/api/network/workspaces.py",
        function_name="create_network_workspace",
        workspace_model_name="NetworkWorkspace",
    ),
)

_COVERED_SOURCE_BOUND_CREATE_EMITTERS = frozenset(
    {
        "backend/api/spreadsheet_workspace/crud/create.py::"
        "create_spreadsheet_workspace::record_edge:1",
        "backend/api/spreadsheet_workspace/crud/create.py::"
        "create_spreadsheet_workspace::record_edge:2",
        "backend/api/network/workspaces.py::create_network_workspace::record_edge:1",
    }
)


_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _tree(site: SourceBoundWorkspaceCreateSite) -> ast.Module:
    return ast.parse((REPO_ROOT / site.path).read_text(), filename=site.path)


def _target_function(
    site: SourceBoundWorkspaceCreateSite,
) -> _Function:
    for node in ast.walk(_tree(site)):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == site.function_name
        ):
            return node
    raise AssertionError(f"{site.path}::{site.function_name} not found")


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _keyword_value(call: ast.Call, keyword: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == keyword:
            return kw.value
    return None


def _is_project_tenant_id(node: ast.AST | None) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "tenant_id"
        and isinstance(node.value, ast.Name)
        and node.value.id == "project"
    )


def _record_edge_calls(function: _Function) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and _call_name(node) == "record_edge"
    ]


def _session_commit_calls(function: _Function) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "commit"
    ]


def _workspace_constructor_calls(
    function: _Function,
    model_name: str,
) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and _call_name(node) == model_name
    ]


def _try_nodes(function: _Function) -> list[ast.Try]:
    return [node for node in ast.walk(function) if isinstance(node, ast.Try)]


def test_all_source_bound_workspace_create_emitters_are_covered() -> None:
    actual = {
        entry.site_id
        for entry in LINEAGE_EMITTER_MANIFEST
        if entry.call_kind is EmitterCallKind.RECORD_EDGE
        and entry.surface_kind is LineageSurfaceKind.WORKSPACE_MODULE
        and entry.site_id.startswith("backend/api/")
        and "::create_" in entry.site_id
        and "source" in entry.locator_contract.lower()
        and "workspace" in entry.locator_contract.lower()
    }
    assert actual == _COVERED_SOURCE_BOUND_CREATE_EMITTERS, (
        "Every source-bound workspace create emitter must be covered by this "
        "fail-closed tenant-visible lineage contract. Add the route to "
        "SOURCE_BOUND_WORKSPACE_CREATE_SITES and the covered emitter set only "
        f"after the route satisfies the contract. Missing: "
        f"{sorted(actual - _COVERED_SOURCE_BOUND_CREATE_EMITTERS)}; stale: "
        f"{sorted(_COVERED_SOURCE_BOUND_CREATE_EMITTERS - actual)}"
    )


@pytest.mark.parametrize(
    "site",
    SOURCE_BOUND_WORKSPACE_CREATE_SITES,
    ids=lambda site: site.function_name,
)
def test_source_bound_workspace_create_sets_workspace_tenant_from_project(
    site: SourceBoundWorkspaceCreateSite,
) -> None:
    function = _target_function(site)
    constructors = _workspace_constructor_calls(function, site.workspace_model_name)
    assert constructors, f"{site.path} must construct {site.workspace_model_name}"
    offenders = [
        constructor.lineno
        for constructor in constructors
        if not _is_project_tenant_id(_keyword_value(constructor, "tenant_id"))
    ]
    assert not offenders, (
        "Source-bound workspace create routes must set the workspace tenant from "
        f"the verified project, not from nullable context. Offending lines: {offenders}"
    )


@pytest.mark.parametrize(
    "site",
    SOURCE_BOUND_WORKSPACE_CREATE_SITES,
    ids=lambda site: site.function_name,
)
def test_source_bound_workspace_edges_use_project_tenant(
    site: SourceBoundWorkspaceCreateSite,
) -> None:
    calls = _record_edge_calls(_target_function(site))
    assert calls, f"{site.path}::{site.function_name} must emit source lineage"
    offenders = [
        call.lineno
        for call in calls
        if not _is_project_tenant_id(_keyword_value(call, "tenant_id"))
    ]
    assert not offenders, (
        "Source-bound workspace create lineage must use project.tenant_id so the "
        f"tenant-scoped graph API can see it. Offending lines: {offenders}"
    )


@pytest.mark.parametrize(
    "site",
    SOURCE_BOUND_WORKSPACE_CREATE_SITES,
    ids=lambda site: site.function_name,
)
def test_source_bound_workspace_create_commits_after_source_lineage(
    site: SourceBoundWorkspaceCreateSite,
) -> None:
    function = _target_function(site)
    edge_lines = [call.lineno for call in _record_edge_calls(function)]
    commit_lines = [call.lineno for call in _session_commit_calls(function)]
    assert edge_lines, f"{site.path}::{site.function_name} must emit source lineage"
    assert commit_lines, f"{site.path}::{site.function_name} must commit its transaction"
    assert min(commit_lines) > max(edge_lines), (
        "Source-bound workspace create routes must not commit the workspace before "
        "required source lineage. A 201 response with missing lineage is forbidden. "
        f"commit lines={commit_lines}, record_edge lines={edge_lines}"
    )


@pytest.mark.parametrize(
    "site",
    SOURCE_BOUND_WORKSPACE_CREATE_SITES,
    ids=lambda site: site.function_name,
)
def test_source_bound_workspace_create_does_not_swallow_source_lineage_failures(
    site: SourceBoundWorkspaceCreateSite,
) -> None:
    function = _target_function(site)
    offenders: list[int] = []
    for try_node in _try_nodes(function):
        if any(
            isinstance(node, ast.Call) and _call_name(node) == "record_edge"
            for node in ast.walk(try_node)
        ):
            offenders.append(try_node.lineno)

    assert not offenders, (
        "Source-bound workspace create routes must fail closed when required source "
        f"lineage cannot be written. Do not wrap record_edge in try/except: {offenders}"
    )
