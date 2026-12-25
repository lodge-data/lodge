"""Contracts for tenant-visible lineage emitters.

Lineage reads are tenant-scoped. Any emitter below that writes a tenantless edge
can create provenance that exists in storage but is invisible to users.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]


def _parse(path: str) -> ast.AST:
    full_path = REPO_ROOT / path
    return ast.parse(full_path.read_text(), filename=str(full_path))


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _literal_kw(node: ast.Call, key: str) -> str | None:
    for keyword in node.keywords:
        if keyword.arg == key and isinstance(keyword.value, ast.Constant):
            value = keyword.value.value
            return value if isinstance(value, str) else None
    return None


def _kw_expr(node: ast.Call, key: str) -> str | None:
    for keyword in node.keywords:
        if keyword.arg == key:
            return ast.unparse(keyword.value)
    return None


def _calls(path: str, name: str) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(_parse(path))
        if isinstance(node, ast.Call) and _call_name(node) == name
    ]


def test_deidentify_document_lineage_uses_project_tenant() -> None:
    record_edges = _calls("backend/api/admin/governance/deidentify.py", "record_edge")
    deidentified_edges = [
        call for call in record_edges if _literal_kw(call, "edge_type") == "deidentified_from"
    ]

    assert len(deidentified_edges) == 1
    assert _kw_expr(deidentified_edges[0], "tenant_id") == "project.tenant_id"


def test_publish_writes_dataset_and_edges_with_project_tenant() -> None:
    published_rows = _calls("backend/core/publishing/service.py", "PublishedDataset")
    publish_edges = _calls("backend/core/publishing/service.py", "record_edge")

    assert len(published_rows) == 1
    assert _kw_expr(published_rows[0], "tenant_id") == "project.tenant_id"

    by_type = {_literal_kw(call, "edge_type"): call for call in publish_edges}
    assert _kw_expr(by_type["publishes"], "tenant_id") == "project.tenant_id"
    assert _kw_expr(by_type["derived_from"], "tenant_id") == "project.tenant_id"


def test_publication_backfill_replays_edges_with_resolved_tenant() -> None:
    backfill_edges = _calls("backend/core/publishing/backfill.py", "record_edge")
    by_type = {_literal_kw(call, "edge_type"): call for call in backfill_edges}

    assert _kw_expr(by_type["publishes"], "tenant_id") == "tenant_id"
    assert _kw_expr(by_type["derived_from"], "tenant_id") == "tenant_id"


def test_chat_attachment_lineage_uses_project_tenant() -> None:
    record_edges = _calls("backend/api/research/conversations.py", "record_edge")
    attachment_edges = [
        call for call in record_edges if _literal_kw(call, "edge_type") == "generated_from"
    ]

    assert len(attachment_edges) == 1
    assert _kw_expr(attachment_edges[0], "tenant_id") == "tenant_id"
    assert _kw_expr(attachment_edges[0], "tenant_id") != "conv.tenant_id"
