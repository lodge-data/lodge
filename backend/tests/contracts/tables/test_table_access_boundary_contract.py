"""Data table rows and blobs are opened only through the governed readers.

Postgres row-level security cannot police Parquet and Iceberg files, so every
viewer read goes through ``backend.core.tables`` and its access scope. This
contract lists the modules that open table storage directly. New readers must
use those boundaries. Reviewed storage writers and governance jobs additionally
pin their exact entry-point guards and runtime proof below.
"""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

import pytest

from backend.tests.contracts.tables.table_data_openers import BACKEND, ROOT, discover

pytestmark = pytest.mark.contract
ALLOWLIST = Path(__file__).with_name("table_data_openers_allowlist.txt")
ACCESS_PACKAGE = "backend/core/tables/access/"
# These are canonical storage boundaries, not general-purpose content readers.
# Every extension needs explicit entry-point guards and actual runtime coverage.
REVIEWED_OPENERS = {
    "backend/core/tables/transactions/schema_reconcile.py": (
        {
            "reconcile_text_columns": {
                "get_access_principal",
                "ReadGovernor.for_complete_copy",
                "open_datatable_arrow_stream",
                "_parquet",
                "_visible_nulls",
            },
        },
        "backend/tests/api/tabular/test_tabular_append_schema.py",
    ),
    "backend/core/tables/duckdb/arrow_null_stream.py": (
        {
            "_parquet": {"datatable_storage_scope", "_get_backend", "_SeekableRangeFile"},
            "_visible_nulls": {
                "governor.skips",
                "governor.apply",
                "_filter_data_file",
            },
            "reconcile_null_first_schema": {
                "stream.governor.visible_columns",
                "_visible_nulls",
                "_parquet",
            },
        },
        "backend/tests/unit/tabular/test_arrow_null_schema_reconciliation.py",
    ),
    "backend/core/tables/ingestion/branch_snapshot.py": (
        {
            "create_branch_snapshot": {
                "_assert_datatable_write_scope",
                "begin_branch_copy",
                "finish_branch_copy",
                "ReadGovernor.for_complete_copy",
                "ObjectAllocation",
                "publish_branch_copy",
                "datatable_storage_scope",
            }
        },
        "backend/tests/integration/branches/test_table_branch_copy_certificates.py",
    ),
    "backend/core/tables/access/selected_stream.py": (
        {
            "open_governed_table_selection": {
                "verify_project_access",
                "enforce_project_policy",
                "visible_table_or_none",
                "ReadGovernor.for_snapshot",
                "selection_head",
            }
        },
        "backend/tests/integration/tabular/test_selected_table_stream.py",
    ),
    "backend/core/tables/transactions/copy_table.py": (
        {
            "copy_selected_table": {
                "verify_project_access",
                "enforce_project_policy",
                "visible_table_or_none",
                "open_governed_table_selection",
                "prepare_destination_rows",
                "ObjectAllocation",
                "publish_table_copy",
            }
        },
        "backend/tests/integration/tabular/test_table_copy_publication.py",
    ),
    "backend/core/tables/transactions/copy_table_iceberg.py": (
        {
            "__init__": {
                "verify_project_access",
                "_assert_datatable_write_scope",
                "selection_head",
            },
            "for_branch": {"begin_branch_copy", "_assert_datatable_write_scope", "copy._create"},
            "_create": {"session.scalar", "catalog_pointer", "self.catalog.create_table"},
            "_record_output": {"self.allocation.register", "output.exists"},
            "discard": {"connection.scalar"},
        },
        "backend/tests/integration/tabular/test_table_copy_rollback.py",
    ),
    "backend/modules/object_storage/allocated_cleanup.py": (
        {
            "delete_allocated_warehouse_object": {
                "require_system_access",
                "session.execute",
                "connection.scalar",
            }
        },
        "backend/tests/integration/pipelines/test_object_allocation_recovery.py",
    ),
    "backend/core/tables/access/metadata.py": (
        {"table_metadata": {"ReadGovernor.for_table", "open_row_stream"}},
        "backend/tests/integration/access/test_access_field_sources.py",
    ),
    "backend/core/tables/transactions/row_rewrite.py": (
        {
            "publish_native_rewrite": {
                "require_system_access",
                "_assert_datatable_write_scope",
                "_advance_branch_head",
            }
        },
        "backend/tests/integration/tabular/test_table_row_rule_backfill.py",
    ),
    "backend/core/tables/transactions/row_rewrite_iceberg.py": (
        {
            "__init__": {"require_system_access"},
            "publish_iceberg_rewrite": {
                "require_system_access",
                "_assert_datatable_write_scope",
                "track_catalog_move",
            },
        },
        "backend/tests/integration/tabular/test_table_row_rule_backfill.py",
    ),
    "backend/modules/permissions/data_access/table_row_access.py": (
        {
            "_rewrite": {
                "require_system_access",
                "RowRuleAuthority",
                "progress.fence",
                "authority.fence",
            }
        },
        "backend/tests/integration/tabular/test_table_row_governance_dispatch.py",
    ),
    "backend/modules/permissions/data_access/table_row_preview.py": (
        {
            "preview_table_row_rule": {
                "require_system_access",
                "RowRuleAuthority",
                "require",
                "progress.fence",
                "authority.fence",
            }
        },
        "backend/tests/integration/tabular/test_table_row_preview.py",
    ),
    "backend/modules/permissions/data_access/table_storage_cleanup.py": (
        {
            "run_table_storage_cleanup": {
                "require_system_access",
                "progress.fence",
                "_claim_object",
                "project_storage_scope",
            }
        },
        "backend/tests/integration/tabular/test_table_storage_cleanup.py",
    ),
    # Deletes a purged organization's Iceberg tables; it never reads their rows.
    "backend/modules/tenants/organization_purge.py": (
        {
            "purge_organization": {"assert_main_branch_external_mutation", "_claim"},
            "_claim": {"lock_purgeable_tenant", "tenant_scope"},
            "_remove_iceberg_tables": {"drop_datatable_table"},
        },
        "backend/tests/integration/access/test_tenant_purge_catalog.py",
    ),
}


def _allowed() -> list[str]:
    return [
        line.strip()
        for line in ALLOWLIST.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]


def test_allowlist_has_no_duplicates() -> None:
    allowed = _allowed()
    assert len(allowed) == len(set(allowed))


def test_no_new_module_opens_table_data_directly() -> None:
    new = discover() - set(_allowed()) - REVIEWED_OPENERS.keys()
    assert not new, (
        "These modules open table files or blobs without the governed readers. "
        "Read rows through backend.core.tables (read_rows, open_row_stream, "
        f"query_datatable, read_datatable_arrow) instead: {sorted(new)}"
    )


def test_allowlist_only_shrinks() -> None:
    stale = (set(_allowed()) | REVIEWED_OPENERS.keys()) - discover()
    assert not stale, (
        f"These modules no longer open table data; remove them from the list: {sorted(stale)}"
    )


def test_null_schema_reconciliation_is_only_called_by_governed_stream() -> None:
    callers = set()
    for relative, tree in _non_test_sources():
        for function in ast.walk(tree):
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(node, ast.Call)
                and _call_path(node.func).split(".")[-1] == "reconcile_null_first_schema"
                for node in ast.walk(function)
            ):
                callers.add((relative, function.name))
    assert callers == {("backend/core/tables/duckdb/arrow_stream.py", "prime")}
    tree = ast.parse((BACKEND / "core/tables/duckdb/arrow_stream.py").read_text())
    opener = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_open_datatable_arrow_stream"
    )
    calls = {
        _call_path(node.func): node.lineno
        for node in ast.walk(opener)
        if isinstance(node, ast.Call)
    }
    assert calls["ReadGovernor.for_snapshot"] < calls["stream.prime"]


def test_schema_repair_entry_points_are_confined_to_locked_writes() -> None:
    callers: dict[str, set[tuple[str, str]]] = {
        "text_candidates_for_parquet": set(),
        "reconcile_text_columns": set(),
    }
    for relative, tree in _non_test_sources():
        for function in ast.walk(tree):
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(function):
                    if isinstance(node, ast.Call):
                        name = _call_path(node.func).split(".")[-1]
                        if name in callers:
                            callers[name].add((relative, function.name))
    assert callers["text_candidates_for_parquet"] == {
        ("backend/core/tables/transactions/compaction_groups.py", "compact_group")
    }
    assert callers["reconcile_text_columns"] == {
        ("backend/core/tables/transactions/commits.py", "commit_append"),
        ("backend/core/tables/transactions/compaction_groups.py", "compact_group"),
    }
    tree = ast.parse((BACKEND / "core/tables/transactions/commits.py").read_text())
    append = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "commit_append"
    )
    calls = {_call_path(n.func): n.lineno for n in ast.walk(append) if isinstance(n, ast.Call)}
    assert calls["require_system_access"] < calls["principal_scope"]
    tree = ast.parse((BACKEND / "core/tables/transactions/schema_reconcile.py").read_text())
    reconcile = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "reconcile_text_columns"
    )
    calls = {_call_path(n.func): n.lineno for n in ast.walk(reconcile) if isinstance(n, ast.Call)}
    assert calls["get_access_principal"] < calls["ReadGovernor.for_complete_copy"]
    assert calls["ReadGovernor.for_complete_copy"] < calls["open_datatable_arrow_stream"]


@cache
def _non_test_sources() -> list[tuple[str, ast.Module]]:
    sources = []
    for path in BACKEND.rglob("*.py"):
        relative = path.relative_to(ROOT).as_posix()
        if "/tests/" in relative or "/migrations/" in relative:
            continue
        sources.append((relative, ast.parse(path.read_text())))
    return sources


def test_legacy_source_attestation_is_confined_to_actual_physical_reader_batches() -> None:
    callers = set()
    for relative, tree in _non_test_sources():
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if any(
                isinstance(node, ast.Call)
                and _call_path(node.func).split(".")[-1] == "attest_legacy_source_rows"
                for node in ast.walk(function)
            ):
                callers.add((relative, function.name))
    # Each caller reads physical batches itself under the current principal's
    # governor, attests legacy rows only at the table's live head, and verifies
    # every attested row before it contributes evidence.
    assert callers == {
        ("backend/core/tables/access/selected_stream.py", "_selected_batches"),
        ("backend/core/tables/access/historical_identity.py", "_match_current_input_rows"),
        ("backend/modules/modeling/input_scan.py", "scan_input_binding"),
    }


def test_complete_physical_inspection_cannot_be_requested_by_metadata_readers() -> None:
    callers = set()
    for relative, tree in _non_test_sources():
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(function):
                if (
                    not isinstance(call, ast.Call)
                    or _call_path(call.func).split(".")[-1] != "for_complete_copy"
                ):
                    continue
                for keyword in call.keywords:
                    if keyword.arg == "inspect_rows":
                        assert (
                            isinstance(keyword.value, ast.Constant) and keyword.value.value is True
                        )
                        callers.add((relative, function.name))
    assert callers == {
        ("backend/core/tables/ingestion/branch_snapshot.py", "create_branch_snapshot"),
        ("backend/modules/managed_pipelines/identity_guard.py", "guard_identity_table"),
        # Copies every row of a template table into a new use case; it reads the
        # rows themselves, so the governor refuses if any of them is hidden.
        ("backend/modules/projects/definition_copy/table_rows.py", "template_table_rows"),
    }


def test_complete_iceberg_scans_are_consumed_by_row_verifying_readers() -> None:
    tree = ast.parse((BACKEND / "core/tables/iceberg/reader.py").read_text())
    consumers = {}
    for function in tree.body:
        if not isinstance(function, ast.FunctionDef):
            continue
        for call in ast.walk(function):
            if (
                isinstance(call, ast.Call)
                and _call_path(call.func) == "_scan"
                and any(keyword.arg == "complete_reader" for keyword in call.keywords)
            ):
                consumers[function.name] = {
                    _call_path(node.func)
                    for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                }
    assert consumers.keys() == {
        "read_iceberg_arrow",
        "register_iceberg_datatable",
        "iceberg_arrow_batch_reader",
    }
    assert "governor.apply" in consumers["read_iceberg_arrow"]
    assert "_checked_reader" in consumers["register_iceberg_datatable"]
    assert "_checked_reader" in consumers["iceberg_arrow_batch_reader"]


def test_only_the_access_package_builds_scopes_and_governors() -> None:
    offenders = []
    local_fixture_count = 0
    for relative, tree in _non_test_sources():
        if relative.startswith(ACCESS_PACKAGE):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if (
                    relative == "backend/scripts/benchmarks/benchmark_materialization_prepare.py"
                    and name == "ReadGovernor"
                    and ast.unparse(node)
                    == "ReadGovernor(TableAccessScope.viewer([]), frozenset())"
                ):
                    fixture = next(f for f in tree.body if getattr(f, "name", None) == "_source")
                    assert isinstance(fixture, ast.FunctionDef) and node in ast.walk(fixture)
                    local_fixture_count += 1
                    continue
                if name in {"TableAccessScope", "ReadGovernor"}:
                    offenders.append(f"{relative}:{node.lineno}")
    assert local_fixture_count == 1
    assert not offenders, (
        "Scopes and governors come from ReadGovernor.for_table, for_complete_copy or system, "
        f"never a constructor: {offenders}"
    )


def test_physical_selection_verification_is_confined_to_its_authenticated_reader() -> None:
    callers = set()
    for relative, tree in _non_test_sources():
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(function):
                if isinstance(call, ast.Call) and any(
                    keyword.arg == "physical_verification" for keyword in call.keywords
                ):
                    callers.add((relative, function.name))
    # The pinned-history readers verify every complete physical row group
    # against its signed source evidence before matching or emitting it.
    assert callers == {
        ("backend/core/tables/access/selected_stream.py", "open_governed_table_selection"),
        ("backend/core/tables/access/pinned_selection.py", "open_pinned_selection"),
        ("backend/core/tables/access/historical_identity.py", "_match_current_input_rows"),
        ("backend/modules/modeling/input_scan.py", "scan_input_binding"),
    }


def _asks_for_system_scope(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "system_scope":
            return True
        if isinstance(func, ast.Attribute) and (
            func.attr == "system_scope"
            or (func.attr == "system" and getattr(func.value, "id", "") == "ReadGovernor")
        ):
            return True
    return False


def test_only_reviewed_system_code_asks_for_the_system_governor() -> None:
    callers = sorted(
        relative
        for relative, tree in _non_test_sources()
        if not relative.startswith(ACCESS_PACKAGE) and _asks_for_system_scope(tree)
    )
    assert callers == [
        "backend/modules/ontology/tabular_mapping/materialization/recovery_iceberg_source.py",
        "backend/modules/permissions/data_access/table_row_access.py",
        "backend/modules/permissions/data_access/table_row_preview.py",
    ]


def _call_path(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return _call_path(node.value) + "." + node.attr
    return ""


def test_reviewed_storage_boundaries_keep_their_exact_entrypoint_guards() -> None:
    for path, (entries, proof) in REVIEWED_OPENERS.items():
        tree = ast.parse((ROOT / path).read_text())
        functions = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert (ROOT / proof).is_file(), (path, proof)
        for entry, guards in entries.items():
            calls = {
                _call_path(node.func)
                for node in ast.walk(functions[entry])
                if isinstance(node, ast.Call)
            }
            assert guards <= calls, (path, entry, sorted(guards - calls))


def test_historical_row_matcher_is_only_reached_after_its_canonical_admission() -> None:
    callers = set()
    for relative, tree in _non_test_sources():
        for function in ast.walk(tree):
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(node, ast.Call)
                and _call_path(node.func).split(".")[-1] == "_match_current_input_rows"
                for node in ast.walk(function)
            ):
                callers.add((relative, function.name))
    assert callers == {
        ("backend/core/tables/access/historical_identity.py", "current_input_row_overlap"),
        ("backend/modules/modeling/input_scan.py", "scan_input_binding"),
    }
    # The model input scan is only reached from the canonical evidence admission,
    # after the retained receipt, column, and current head checks.
    scanners = set()
    for relative, tree in _non_test_sources():
        for function in ast.walk(tree):
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(node, ast.Call)
                and _call_path(node.func).split(".")[-1] == "scan_input_binding"
                for node in ast.walk(function)
            ):
                scanners.add((relative, function.name))
    assert scanners == {("backend/modules/modeling/snapshot_inputs.py", "_table_evidence")}
    tree = ast.parse((BACKEND / "modules/modeling/snapshot_inputs.py").read_text())
    head = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_current_model_input_head"
    )
    assert any(
        isinstance(node, ast.Call)
        and _call_path(node.func) == "selection_head"
        and isinstance(node.args[2], ast.Tuple)
        and not node.args[2].elts
        for node in ast.walk(head)
    )
    strings = " ".join(
        node.value
        for node in ast.walk(head)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )
    assert "lodge_pipeline_snapshot_source_evidence" in strings
    assert "properties" in strings and "read" in strings and "export" in strings
