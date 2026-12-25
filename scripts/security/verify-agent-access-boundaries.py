#!/usr/bin/env python3
"""Prove access guards have behavioral coverage with valid bypass mutations.

Run through the backend development environment. Each mutation is restored in
finally, and a syntax/collection/fixture error cannot count as a killed mutant.
Complete subprocess output is preserved under the specified evidence directory.
Use --case for focused reruns; release evidence must cover every case.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST_FILE = "backend/tests/contracts/agent/test_access_role_boundaries.py"

# Each case removes an enforcement decision at a real production call site.
CASES = (
    (
        "key-owner",
        "backend/api/auth/api_key_principal.py",
        "backend/tests/api/access/test_api_key_auth.py::TestApiKeyAuth::test_disabled_owner_key_rejected",
        "_resolve_api_key_user_sync",
        "user_row.is_active",
    ),
    (
        "credential-refresh",
        "backend/core/agent/authorized_tools.py",
        "backend/tests/contracts/agent/test_agent_credential_revocation_contract.py::test_registered_tool_rechecks_key[revoke]",
        "agent_principal",
        "credential_is_current",
    ),
    (
        "ontology",
        "backend/core/agent/ontology_query_tool.py",
        "test_chat_without_data_read_cannot_query_ontology",
        "_execute_sync",
        "caller_capabilities",
    ),
    (
        "sql",
        "backend/core/agent/project_sql_query_tool.py",
        "backend/tests/contracts/agent/test_isolated_sql_property_access.py::"
        "test_viewer_sql_cannot_read_sensitive_property",
        "_execute_sql",
        "self._read_allowed",
    ),
    (
        "dispatch",
        "backend/core/agent/authorized_tools.py",
        "backend/tests/contracts/agent/test_agent_dispatch_revocation_contract.py::"
        "test_registered_document_read_denies_after_tool_grant_revocation",
        "execute",
        "delegated_agent_tool_names",
    ),
    (
        "api-key",
        "backend/api/auth/api_key_access.py",
        "test_zero_scope_personal_api_key_cannot_create_chat",
        None,
        None,
    ),
    (
        "delegation",
        "backend/core/agent/delegation.py",
        "test_chat_without_asset_read_cannot_discover_document_tools",
        None,
        None,
    ),
    (
        "context",
        "backend/core/agent/context_visibility.py",
        "test_chat_without_data_read_cannot_receive_ontology_counts",
        None,
        None,
    ),
    (
        "attachments",
        "backend/core/agent/run_python/input_staging.py",
        "backend/tests/contracts/agent/test_attachment_access_contract.py::test_attachment_download_enforces_current_data_authority[content-capability-False]",
        "_stage_conversation_inputs",
        "authz.capabilities",
    ),
    (
        "operation-catalog",
        "backend/core/agent/project_sql_query_tool.py",
        "backend/tests/contracts/agent/test_project_sql_visibility_contract.py::test_ontology_read_does_not_grant_operation_run_catalog",
        "_execute_sql",
        "operation.run.read",
    ),
    (
        "graph-branch",
        "backend/core/agent/project_sql_views.py",
        "backend/tests/contracts/agent/test_project_sql_visibility_contract.py::test_main_graph_sql_cannot_read_a_branch_entity",
        None,
        None,
    ),
    (
        "principal-refresh",
        "backend/core/agent/authorized_tools.py",
        "backend/tests/contracts/agent/test_agent_principal_revocation_contract.py::test_demoted_reader_cannot_use_stale_admin_for_branch_write",
        None,
        None,
    ),
    (
        "turn-memo",
        "backend/core/agent/authorized_tools.py",
        "backend/tests/contracts/agent/test_agent_principal_revocation_contract.py::test_branch_write_cannot_reuse_enclosing_turn_authority",
        None,
        None,
    ),
    (
        "search",
        "backend/modules/search/agent_search/engine.py",
        "backend/tests/contracts/agent/test_agent_operation_record_access_contract.py::"
        "test_agent_search_hides_agent_restricted_records_and_fields",
        None,
        None,
    ),
)


def mutation(source: str, case: tuple) -> str:
    name, _, _, function, match = case
    lines = source.splitlines(keepends=True)
    tree = ast.parse(source)
    if function:
        candidates = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function
        ]
        guards = [
            node
            for func in candidates
            for node in ast.walk(func)
            if isinstance(node, ast.If) and match in ast.unparse(node.test)
        ]
        if len(guards) != 1:
            raise ValueError(f"{name}: enforcement guard must resolve uniquely")
        guard = guards[0]
        end = guard.body[0].lineno - 1
        indent = " " * guard.col_offset
        # Replace only the condition. The guarded body remains syntactically valid.
        lines[guard.lineno - 1 : end] = [indent + "if False:\n"]
        result = "".join(lines)
    else:
        replacements = {
            "principal-refresh": (
                "auth_user.is_admin = auth_user.is_admin and row.is_admin",
                "auth_user.is_admin = auth_user.is_admin",
            ),
            "api-key": (
                "    raise HTTPException(\n        status_code=status.HTTP_403_FORBIDDEN,\n"
                '        detail="This operation is not available to API keys.",\n    )',
                "    return",
            ),
            "delegation": ("return domain_allows(tool, caller_capabilities) and (", "return ("),
            "context": ("return caller, allowed, visible", "return caller, allowed, sources"),
            "search": (
                "documents = govern_entity_documents(session, project_id, documents)",
                "documents = documents",
            ),
        }
        if name == "turn-memo":
            wrapper = next(
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == "AuthorizedTool"
            )
            execute = next(
                node
                for node in wrapper.body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "execute"
            )
            memo = execute.body[0]
            if not isinstance(memo, ast.With) or not any(
                "authz_memo_scope" in ast.unparse(item.context_expr) for item in memo.items
            ):
                raise ValueError("dispatch must begin with its own authorization memo")
            action = memo.body[-1]
            if not isinstance(action, ast.With) or not any(
                isinstance(node, ast.Await)
                and isinstance(node.value, ast.Call)
                and ast.unparse(node.value.func) == "self._tool.execute"
                for node in ast.walk(action)
            ):
                raise ValueError("dispatch must retain its final scoped action")
            # Remove the fresh memo around the action, preserving its tenant
            # and principal scopes so only memo confinement is being tested.
            start, action_end = action.lineno - 1, action.end_lineno
            lines[start:action_end] = [
                line[4:] if line.strip() else line for line in lines[start:action_end]
            ]
            result = "".join(lines)
            ast.parse(result)
            return result
        if name == "graph-branch":
            old = "                  {entity_scope}"
            function = next(
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == "_create_graph_temp_views"
            )
            block = "".join(lines[function.lineno - 1 : function.end_lineno])
            if block.count(old) != 1:
                raise ValueError("graph node branch predicate must resolve uniquely")
            replacement = block.replace(old, "", 1)
            result = source.replace(block, replacement, 1)
            ast.parse(result)
            return result
        old, new = replacements[name]
        if source.count(old) != 1:
            raise ValueError(f"{name}: enforcement expression must resolve uniquely")
        result = source.replace(old, new)
    ast.parse(result)  # Compilation failure is never behavioral coverage.
    return result


def test_node(test: str) -> str:
    return test if "::" in test else f"{TEST_FILE}::{test}"


def run_test(test: str, destination: Path):
    destination = destination.resolve()
    destination.with_suffix(".json").unlink(missing_ok=True)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            test_node(test),
            "-q",
            "--tb=short",
            "-p",
            "scripts.security.access_boundary_report",
            "--boundary-report",
            str(destination.with_suffix(".json")),
        ],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    destination.write_text(result.stdout)
    return result


def behavioral_kill(returncode: int, node: str, reports: list[dict]) -> bool:
    failures = [report for report in reports if report["error"] is not None]
    return (
        returncode == 1
        and len(failures) == 1
        and failures[0]["nodeid"] == node
        and failures[0]["phase"] == "call"
        and failures[0]["error"] == "AssertionError"
        and failures[0]["assertion_in_test"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--case", action="append", choices=[case[0] for case in CASES])
    args = parser.parse_args()
    args.evidence_dir.mkdir(parents=True, exist_ok=True)
    cases = [case for case in CASES if args.case is None or case[0] in args.case]
    for case in cases:
        name, filename, test, _, _ = case
        baseline = run_test(test, args.evidence_dir / f"{name}-baseline.log")
        if baseline.returncode:
            raise RuntimeError(f"{name}: baseline must pass before mutation")
        path = ROOT / filename
        original = path.read_text()
        try:
            path.write_text(mutation(original, case))
            result = run_test(test, args.evidence_dir / f"{name}-mutant.log")
        finally:
            path.write_text(original)
        evidence = json.loads((args.evidence_dir / f"{name}-mutant.json").read_text())
        if not behavioral_kill(result.returncode, test_node(test), evidence):
            raise RuntimeError(f"{name}: only the selected test's assertion can prove enforcement")
        print(f"Killed {name} bypass; baseline passed and its denial assertion failed.", flush=True)
    print(f"All {len(cases)} selected enforcement mutations killed.")


if __name__ == "__main__":
    main()
