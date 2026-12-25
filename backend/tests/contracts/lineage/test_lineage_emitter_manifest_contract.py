"""Deterministic coverage gate for lineage/materialization emitters."""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pytest

from backend.modules.lineage.capabilities import get_lineage_capability
from backend.modules.lineage.emitter_manifest import (
    LINEAGE_EMITTER_MANIFEST,
    EmitterCallKind,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_ROOT = REPO_ROOT / "backend"
_EXCLUDED_PARTS = {"tests", "migrations", "__pycache__"}
_MATERIALIZED_VERB_FRAGMENT = "materialized"
_CANONICAL_PAYLOAD_BUILDER = "build_materialization_event_payload"
_ALLOWED_DIRECT_ASSET_MATERIALIZATION = {
    "backend/modules/lineage/service/materializations.py::record_materialization::asset_materialization_row:1"
}
_KNOWN_RECORD_EDGE_EXPLICIT_EMITTER_GAPS = frozenset(
    {
        "backend/api/admin/governance/deidentify.py::deidentify_document::record_edge:1",
        "backend/api/managed_pipelines/transform_helpers.py::_copy_transform_for_pipeline_node::record_edge:1",
        "backend/api/document_workspaces/helpers.py::_add_source_workspace::record_edge:1",
        "backend/api/network/workspaces.py::create_network_workspace::record_edge:1",
        "backend/api/network/workspaces.py::pin_entity_to_workspace::record_edge:1",
        "backend/api/spreadsheet_workspace/crud/create.py::create_spreadsheet_workspace::record_edge:1",
        "backend/api/spreadsheet_workspace/crud/create.py::create_spreadsheet_workspace::record_edge:2",
        "backend/core/agent/sql_exec/lineage.py::_emit_ctas_lineage::record_edge:1",
        "backend/core/connectors/lineage/emission.py::emit_connector_output_lineage::record_edge:1",
        "backend/core/ingestion/handlers.py::StructuredTableHandler.handle::record_edge:1",
        "backend/core/ontology/extraction/single_pass_entities.py::_project_extracted_entity::record_edge:1",
        "backend/core/ontology/resolution/support.py::_emit_entity_lineage::record_edge:1",
        "backend/core/ontology/tabular/commit.py::_emit_tabular_agent_entity_lineage::record_edge:1",
        "backend/core/publishing/backfill.py::_backfill_one::record_edge:1",
        "backend/core/publishing/backfill.py::_backfill_one::record_edge:2",
        "backend/core/publishing/service.py::publish::record_edge:1",
        "backend/core/publishing/service.py::publish::record_edge:2",
        "backend/core/workspace_materialization/document_workspace.py::materialize_document_workspace::record_edge:1",
        "backend/core/workspace_materialization/document_workspace.py::materialize_document_workspace::record_edge:2",
        "backend/scripts/backfills/backfill_pipeline_audit.py::_backfill_entity_extraction::record_edge:1",
    }
)
_ALLOWED_RECORD_EDGE_TRY_GAPS = frozenset()


@dataclass(frozen=True)
class _CallSite:
    site_id: str
    call_kind: str
    node: ast.Call
    qualname: str
    path: Path


def _production_python_files() -> list[Path]:
    return sorted(
        path
        for path in BACKEND_ROOT.rglob("*.py")
        if not (_EXCLUDED_PARTS & set(path.relative_to(REPO_ROOT).parts))
    )


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _literal_kw(node: ast.Call, key: str) -> str | None:
    for kw in node.keywords:
        if kw.arg != key:
            continue
        value = kw.value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return value.value
    return None


def _kw_value(node: ast.Call, key: str) -> ast.AST | None:
    for kw in node.keywords:
        if kw.arg == key:
            return kw.value
    return None


class _EmitterVisitor(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.stack: list[str] = []
        self.counts: defaultdict[tuple[str, str], int] = defaultdict(int)
        self.calls: list[_CallSite] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        call_name = _call_name(node)
        call_kind: str | None = None
        if call_name in {"DomainEvent", "build_domain_event"}:
            verb = _literal_kw(node, "verb")
            if verb and _MATERIALIZED_VERB_FRAGMENT in verb:
                call_kind = EmitterCallKind.MATERIALIZED_DOMAIN_EVENT.value
        elif call_name == "record_edge":
            call_kind = EmitterCallKind.RECORD_EDGE.value
        elif call_name == "record_materialization":
            call_kind = EmitterCallKind.RECORD_MATERIALIZATION.value
        elif call_name == "record_citations":
            call_kind = EmitterCallKind.RECORD_CITATIONS.value
        elif call_name == "record_asset_edges_bulk":
            call_kind = EmitterCallKind.RECORD_ASSET_EDGES_BULK.value
        elif call_name == "insert_asset_edges_bulk":
            call_kind = EmitterCallKind.INSERT_ASSET_EDGES_BULK.value
        elif call_name == "AssetMaterialization":
            call_kind = "asset_materialization_row"

        if call_kind is not None:
            qualname = ".".join(self.stack) or "<module>"
            key = (qualname, call_kind)
            self.counts[key] += 1
            rel = self.path.relative_to(REPO_ROOT).as_posix()
            site_id = f"{rel}::{qualname}::{call_kind}:{self.counts[key]}"
            self.calls.append(
                _CallSite(
                    site_id=site_id,
                    call_kind=call_kind,
                    node=node,
                    qualname=qualname,
                    path=self.path,
                )
            )
        self.generic_visit(node)


class _RecordEdgeTryVisitor(_EmitterVisitor):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self._try_depth = 0
        self.record_edge_try_sites: set[str] = set()

    def visit_Try(self, node: ast.Try) -> None:
        self._try_depth += 1
        self.generic_visit(node)
        self._try_depth -= 1

    def visit_Call(self, node: ast.Call) -> None:
        before_count = len(self.calls)
        super().visit_Call(node)
        if len(self.calls) == before_count:
            return
        call = self.calls[-1]
        if self._try_depth > 0 and call.call_kind == EmitterCallKind.RECORD_EDGE.value:
            self.record_edge_try_sites.add(call.site_id)


def _scan_call_sites() -> list[_CallSite]:
    calls: list[_CallSite] = []
    for path in _production_python_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        visitor = _EmitterVisitor(path)
        visitor.visit(tree)
        calls.extend(visitor.calls)
    return sorted(calls, key=lambda call: call.site_id)


def _record_edge_calls_inside_try() -> set[str]:
    sites: set[str] = set()
    for path in _production_python_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        visitor = _RecordEdgeTryVisitor(path)
        visitor.visit(tree)
        sites.update(visitor.record_edge_try_sites)
    return sites


def _manifest_site_ids() -> set[str]:
    return {entry.site_id for entry in LINEAGE_EMITTER_MANIFEST}


@lru_cache(maxsize=None)
def _canonical_assignments_by_function(path: Path) -> dict[str, frozenset[str]]:
    tree = ast.parse(path.read_text(), filename=str(path))
    assignments: dict[str, set[str]] = defaultdict(set)
    stack: list[str] = []

    class Visitor(ast.NodeVisitor):
        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_Assign(self, node: ast.Assign) -> None:
            if (
                isinstance(node.value, ast.Call)
                and _call_name(node.value) == _CANONICAL_PAYLOAD_BUILDER
            ):
                qualname = ".".join(stack) or "<module>"
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assignments[qualname].add(target.id)
            self.generic_visit(node)

    Visitor().visit(tree)
    return {qualname: frozenset(names) for qualname, names in assignments.items()}


def _uses_canonical_payload_builder(call: _CallSite, keyword: str) -> bool:
    value = _kw_value(call.node, keyword)
    if isinstance(value, ast.Call):
        return _call_name(value) == _CANONICAL_PAYLOAD_BUILDER
    if isinstance(value, ast.Name):
        return value.id in _canonical_assignments_by_function(call.path).get(call.qualname, set())
    return False


def test_every_low_level_lineage_emitter_has_manifest_entry() -> None:
    actual = {
        call.site_id for call in _scan_call_sites() if call.call_kind != "asset_materialization_row"
    }
    expected = _manifest_site_ids()
    assert actual == expected


def test_manifest_entries_match_real_call_kind() -> None:
    actual = {
        call.site_id: call.call_kind
        for call in _scan_call_sites()
        if call.call_kind != "asset_materialization_row"
    }
    for entry in LINEAGE_EMITTER_MANIFEST:
        assert actual[entry.site_id] == entry.call_kind.value


def test_manifest_entries_reference_lineage_capabilities() -> None:
    for entry in LINEAGE_EMITTER_MANIFEST:
        capability = get_lineage_capability(entry.surface_kind, entry.surface_id)
        assert capability is not None, (
            f"{entry.site_id} references missing lineage capability "
            f"{entry.surface_kind.value}:{entry.surface_id}"
        )


def test_no_direct_asset_materialization_rows_outside_lineage_service() -> None:
    actual = {
        call.site_id for call in _scan_call_sites() if call.call_kind == "asset_materialization_row"
    }
    assert actual == _ALLOWED_DIRECT_ASSET_MATERIALIZATION


def test_materialized_domain_events_use_canonical_payload_builder() -> None:
    events = [
        call
        for call in _scan_call_sites()
        if call.call_kind == EmitterCallKind.MATERIALIZED_DOMAIN_EVENT.value
    ]
    assert events
    for event in events:
        assert _uses_canonical_payload_builder(event, "payload"), (
            f"{event.site_id} must build payload with {_CANONICAL_PAYLOAD_BUILDER}"
        )


def test_record_materialization_metadata_uses_canonical_payload_builder() -> None:
    calls = [
        call
        for call in _scan_call_sites()
        if call.call_kind == EmitterCallKind.RECORD_MATERIALIZATION.value
    ]
    assert calls
    for call in calls:
        assert _uses_canonical_payload_builder(call, "metadata"), (
            f"{call.site_id} must build metadata with {_CANONICAL_PAYLOAD_BUILDER}"
        )


def test_record_edge_emitters_are_explicit_or_tracked_as_legacy_gaps() -> None:
    missing = {
        call.site_id
        for call in _scan_call_sites()
        if call.call_kind == EmitterCallKind.RECORD_EDGE.value
        and _kw_value(call.node, "emitter") is None
    }

    assert missing == _KNOWN_RECORD_EDGE_EXPLICIT_EMITTER_GAPS, (
        "Every production record_edge call must pass an explicit EmitterEnvelope, "
        "or be tracked as a reviewed legacy gap. This prevents new lineage emitters "
        "from silently defaulting to system/human-ish provenance. "
        f"New untracked gaps: {sorted(missing - _KNOWN_RECORD_EDGE_EXPLICIT_EMITTER_GAPS)}; "
        f"fixed tracked gaps: {sorted(_KNOWN_RECORD_EDGE_EXPLICIT_EMITTER_GAPS - missing)}"
    )


def test_record_edge_emitters_do_not_hide_required_lineage_failures() -> None:
    hidden = _record_edge_calls_inside_try()

    assert hidden == _ALLOWED_RECORD_EDGE_TRY_GAPS, (
        "Production record_edge calls must not sit inside try/except blocks. "
        "Required lineage must fail closed; wrap in session.begin_nested() for "
        "clean rollback, but let failures propagate so missing provenance cannot "
        "be silently shipped. "
        f"New hidden emitters: {sorted(hidden - _ALLOWED_RECORD_EDGE_TRY_GAPS)}; "
        f"fixed tracked gaps: {sorted(_ALLOWED_RECORD_EDGE_TRY_GAPS - hidden)}"
    )
