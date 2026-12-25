#!/usr/bin/env python3
"""Verify SQL reader safety guards against behavioral tests.

Run in an isolated workspace with a disposable local test database:
    LODGE_LOCAL_TEST_DB_NAME=<database> python3 scripts/security/verify-sql-reader-guards.py

Each source file must be clean. The script verifies the unmodified tests, then
changes one guard at a time and restores the file even if a test fails.
"""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
unit = "backend/tests/unit/apps/test_project_sql_isolated.py"
CASES = [
    (
        "page-size",
        "backend/core/agent/project_sql_results.py",
        " or not 1 <= raw <= maximum",
        "",
        f"{unit}::test_invalid_sql_page_is_refused_before_admission_or_database",
    ),
    (
        "offset",
        "backend/core/agent/project_sql_query_tool.py",
        " or not 0 <= offset <= MAX_SQL_OFFSET",
        "",
        f"{unit}::test_invalid_sql_page_is_refused_before_admission_or_database",
    ),
    (
        "parent-preflight",
        "backend/core/agent/project_sql_query_tool.py",
        "        error = _page_error(tool_input)\n        if error:\n"
        '            return {"error": error}\n        try:',
        "        error = None\n        if error:\n"
        '            return {"error": error}\n        try:',
        f"{unit}::test_invalid_sql_page_is_refused_before_admission_or_database",
    ),
    (
        "child-preflight",
        "backend/core/agent/project_sql_query_tool.py",
        "    def _execute_sync(self, tool_input: dict[str, Any]) -> dict[str, Any]:\n"
        "        error = _page_error(tool_input)",
        "    def _execute_sync(self, tool_input: dict[str, Any]) -> dict[str, Any]:\n"
        "        error = None",
        f"{unit}::test_invalid_sql_page_is_refused_before_admission_or_database",
    ),
    (
        "sql-dispatch",
        "backend/core/agent/project_sql_query_tool.py",
        '                reader_kind="project_sql",\n',
        "",
        f"{unit}::test_sql_dispatch_uses_supervisor_and_keeps_refreshed_table_metadata",
    ),
    (
        "project-admission",
        "backend/core/agent/supervised_reads/process_admission.py",
        'f"{prefix}:project:{project}"',
        'f"{prefix}:project:{uuid.uuid4()}"',
        f"{unit}::test_sql_and_workbook_reads_share_concurrency_limits[project]",
    ),
    (
        "tenant-admission",
        "backend/core/agent/supervised_reads/process_admission.py",
        'f"{prefix}:tenant:{tenant}"',
        'f"{prefix}:tenant:{uuid.uuid4()}"',
        f"{unit}::test_sql_and_workbook_reads_share_concurrency_limits[tenant]",
    ),
    (
        "global-admission",
        "backend/core/agent/supervised_reads/process_admission.py",
        'f"{prefix}:global"',
        'f"{prefix}:global:{uuid.uuid4()}"',
        f"{unit}::test_sql_and_workbook_reads_share_concurrency_limits[global]",
    ),
    (
        "cancel-identity",
        "backend/core/agent/supervised_reads/cancel_entry.py",
        'prefixes = ("lodge-sheet-", "lodge-sql-")',
        'prefixes = ("lodge-sheet-",)',
        f"{unit}::test_stopping_sql_kills_the_real_database_statement[cancel]",
    ),
    (
        "cancel-validation",
        "backend/core/agent/supervised_reads/cancel_entry.py",
        'if len(token) != 32 or any(character not in "0123456789abcdef" for character in token):',
        "if False:",
        f"{unit}::test_cleanup_refuses_non_reader_session_names_before_connecting",
    ),
    (
        "wall-clock-watchdog",
        "backend/core/agent/supervised_reads/watchdog_entry.py",
        'return reader.wait(timeout=header["timeout_seconds"])',
        "return reader.wait()",
        f"{unit}::test_stopping_sql_kills_the_real_database_statement[stalled]",
    ),
    (
        "connect-timeouts",
        "backend/core/agent/supervised_reads/reader_entry.py",
        '    event.listen(engine, "connect", _prime_reader_connection)\n',
        "",
        f"{unit}::test_connection_timeouts_are_set_before_runtime_role_check",
    ),
    (
        "preserve-statement-timeout",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "THEN '15000ms' ELSE current_setting('statement_timeout') END, false)",
        "THEN '15000ms' ELSE '15000ms' END, false)",
        f"{unit}::test_connection_setup_preserves_stricter_database_timeouts",
    ),
    (
        "preserve-idle-timeout",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "current_setting('idle_in_transaction_session_timeout') END, false)",
        "'10000ms' END, false)",
        f"{unit}::test_connection_setup_preserves_stricter_database_timeouts",
    ),
    (
        "persist-connection-timeouts",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "    connection.autocommit = True",
        "    pass",
        f"{unit}::test_reader_engine_checks_the_real_runtime_role",
    ),
    (
        "sql-statement-budget",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "with statement_budget(\n"
        "                        statement_ms=15_000, total_seconds=30, "
        "idle_transaction_ms=10_000\n"
        "                    ):",
        'with __import__("contextlib").nullcontext():',
        f"{unit}::test_sql_child_runs_with_a_statement_budget",
    ),
    (
        "evidence",
        "backend/core/agent/supervised_reads/process_runtime.py",
        "            evidence.add(list(returned.sources.values()), "
        "returned.reads, returned.exports)",
        "            pass",
        f"{unit}::test_sql_reads_authorized_project_data",
    ),
    (
        "startup-error-redaction",
        "backend/core/agent/supervised_reads/reader_entry.py",
        '"Reader could not complete the request."',
        "str(exc)",
        "backend/tests/unit/tabular/test_spreadsheet_process_admission.py::"
        "test_reader_startup_error_does_not_expose_configuration",
    ),
    (
        "sql-page-fetch-entry",
        "backend/core/agent/project_sql_execution.py",
        "                max_rows=max_rows + 1,\n",
        "",
        "backend/tests/core/agent/test_project_sql_query_tool.py::"
        "test_table_sql_pages_without_rewriting_the_query",
    ),
    (
        "sql-page-fetch-governed",
        "backend/core/agent/project_sql_evidence.py",
        "            derived_inputs=derived_inputs,\n            max_rows=max_rows,\n",
        "            derived_inputs=derived_inputs,\n",
        "backend/tests/core/agent/test_project_sql_query_tool.py::"
        "test_table_sql_pages_without_rewriting_the_query",
    ),
    (
        "sql-page-fetch-registered",
        "backend/core/agent/project_sql_evidence.py",
        "result = query_registered_arrow_inputs(sql, inputs(), max_rows=max_rows)",
        "result = query_registered_arrow_inputs(sql, inputs())",
        "backend/tests/core/agent/test_project_sql_query_tool.py::"
        "test_table_sql_pages_without_rewriting_the_query",
    ),
    (
        "sql-page-fetch-historical",
        "backend/core/agent/project_sql_evidence.py",
        "session, sql, tables, transaction_overrides=transaction_overrides, max_rows=max_rows",
        "session, sql, tables, transaction_overrides=transaction_overrides",
        "backend/tests/core/agent/test_sql_exec_branch_overrides.py::"
        "TestQueryProjectSqlBranchOverrides::test_query_project_sql_honours_checkout",
    ),
    (
        "reader-memory-entry",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "        _set_reader_memory_limits()\n",
        "",
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_reader_fails_closed_if_memory_limit_cannot_be_set",
    ),
    (
        "reader-memory-enforcement",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))",
        "    pass",
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_linux_reader_memory_cap_preserves_stricter_limits",
    ),
    (
        "reader-memory-ceiling",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "_MAX_ADDRESS_SPACE_BYTES = 2048 * 1024 * 1024",
        "_MAX_ADDRESS_SPACE_BYTES = 4096 * 1024 * 1024",
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_linux_reader_memory_cap_preserves_stricter_limits",
    ),
    (
        "reader-memory-existing-limits",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "    limits.extend(value for value in (soft, hard) if value != resource.RLIM_INFINITY)",
        "    pass",
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_linux_reader_memory_cap_preserves_stricter_limits",
    ),
    (
        "reader-memory-threads",
        "backend/core/agent/supervised_reads/reader_entry.py",
        '        os.environ[name] = "1"',
        '        os.environ[name] = "64"',
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_linux_reader_memory_cap_preserves_stricter_limits",
    ),
    (
        "reader-memory-arenas",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "    _limit_malloc_arenas()\n",
        "    pass\n",
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_linux_reader_memory_cap_preserves_stricter_limits",
    ),
    (
        "reader-memory-arena-refusal",
        "backend/core/agent/supervised_reads/reader_entry.py",
        "    if ctypes.CDLL(None).mallopt(_M_ARENA_MAX, _READER_MALLOC_ARENAS) != 1:",
        "    if False:",
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_linux_reader_refuses_to_run_without_its_arena_limit",
    ),
    (
        "reader-memory-arrow-pool",
        "backend/core/agent/supervised_reads/reader_entry.py",
        '    os.environ["ARROW_DEFAULT_MEMORY_POOL"] = "system"',
        '    os.environ["ARROW_DEFAULT_MEMORY_POOL"] = "jemalloc"',
        "backend/tests/unit/misc/test_reader_memory_limits.py::"
        "test_linux_reader_memory_cap_preserves_stricter_limits",
    ),
    (
        "reader-memory-local-admission",
        "backend/core/agent/supervised_reads/process_admission.py",
        "_LOCAL_LIMIT = 1",
        "_LOCAL_LIMIT = 2",
        "backend/tests/unit/tabular/test_spreadsheet_process_admission.py::"
        "test_second_local_reader_is_refused_before_it_starts",
    ),
    (
        "reader-memory-replica-admission",
        "backend/core/agent/supervised_reads/process_admission.py",
        "_REPLICA_LIMIT = 1",
        "_REPLICA_LIMIT = 2",
        "backend/tests/unit/tabular/test_spreadsheet_process_admission.py::"
        "test_replica_limit_blocks_a_reader_in_another_process",
    ),
    (
        "reader-memory-replica-key",
        "backend/core/agent/supervised_reads/process_admission.py",
        '        f"{prefix}:replica:{replica}",\n',
        "",
        "backend/tests/unit/tabular/test_spreadsheet_process_admission.py::"
        "test_replica_limit_blocks_a_reader_in_another_process",
    ),
    (
        "reader-memory-replica-identity",
        "backend/core/agent/supervised_reads/process_admission.py",
        "    if not replica:\n",
        "    if False:\n",
        "backend/tests/unit/tabular/test_spreadsheet_process_admission.py::"
        "test_missing_replica_identity_refuses_without_leaking_capacity",
    ),
]

COMMAND = [
    "./scripts/dev-local-env.sh",
    "--",
    "uv",
    "run",
    "--no-project",
    "--python",
    "3.12",
    "--with-requirements",
    "backend/requirements.lock",
    "--with-requirements",
    "backend/requirements-dev.txt",
    "pytest",
]


def _run(tests: list[str], *, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*COMMAND, *tests, "-xq"],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", choices=[case[0] for case in CASES])
    args = parser.parse_args()
    cases = [case for case in CASES if args.case is None or case[0] in args.case]
    paths = sorted({case[1] for case in cases})
    status = subprocess.run(
        ["git", "status", "--porcelain", "--", *paths],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    if status.stdout:
        print("Refusing to mutate uncommitted source files:\n" + status.stdout, file=sys.stderr)
        return 2
    for name, rel, old, _new, _test in cases:
        count = (ROOT / rel).read_text().count(old)
        if count != 1:
            print(f"{name}: mutation pattern matched {count} times", file=sys.stderr)
            return 2
    try:
        baseline = _run(list(dict.fromkeys(case[4] for case in cases)), timeout=420)
    except subprocess.TimeoutExpired:
        print("Unmodified tests exceeded their deadline.", file=sys.stderr)
        return 2
    if baseline.returncode:
        print("Unmodified tests failed; mutation results would not be meaningful.", file=sys.stderr)
        print(baseline.stdout[-8000:], file=sys.stderr)
        return 2
    print("Unmodified tests passed.", flush=True)
    failures = []
    for name, rel, old, new, test in cases:
        path = ROOT / rel
        original = path.read_text()
        try:
            path.write_text(original.replace(old, new, 1))
            started = time.monotonic()
            result = _run([test])
            killed = (
                result.returncode == 1
                and "FAILED " in result.stdout
                and "ERROR collecting" not in result.stdout
            )
            print(
                f"{name}: {'killed' if killed else 'SURVIVED OR INVALID'} "
                f"({time.monotonic() - started:.1f}s)",
                flush=True,
            )
            if not killed:
                failures.append(name)
                print(result.stdout[-4000:], file=sys.stderr)
        except subprocess.TimeoutExpired:
            failures.append(name)
            print(f"{name}: test exceeded its deadline", file=sys.stderr)
        finally:
            path.write_text(original)
    if failures:
        print("Unresolved mutations: " + ", ".join(failures), file=sys.stderr)
        return 1
    print("All selected mutations were killed.")
    return 0


def _interrupt(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _interrupt)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Interrupted; the active source file was restored.", file=sys.stderr)
        sys.exit(130)
