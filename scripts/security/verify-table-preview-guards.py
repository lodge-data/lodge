#!/usr/bin/env python3
"""Run behavioral mutations for bounded table previews in an isolated workspace."""

from __future__ import annotations

import importlib.util
import signal
import sys
from pathlib import Path

engine_path = Path(__file__).with_name("verify-sql-reader-guards.py")
spec = importlib.util.spec_from_file_location("reader_guard_mutations", engine_path)
if spec is None or spec.loader is None:
    raise RuntimeError("Reader guard mutation harness is unavailable")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)
engine.__doc__ = __doc__
engine.CASES = [
    (
        "locator-visibility",
        "backend/api/tables/preview/preview.py",
        "if ReadGovernor.for_table(session, dt).unrestricted",
        "if True",
        "backend/tests/integration/tabular/test_table_preview_locator_visibility.py::"
        "test_locator_does_not_disclose_hidden_contribution",
    ),
    (
        "locator-visible-identity",
        "backend/api/tables/preview/helpers.py",
        "if all(\n"
        "            key in row and _json_safe_scalar(row[key]) == value for key, value in identity.items()\n"
        "        )",
        "if True",
        "backend/tests/integration/tabular/test_table_preview_locator_visibility.py::"
        "test_locator_does_not_disclose_hidden_contribution",
    ),
    (
        "recent-row-retention",
        "backend/api/tables/preview/recent.py",
        "deque(maxlen=limit)",
        "deque()",
        "backend/tests/unit/tabular/test_recent_rows_bounded.py::test_recent_rows_retains_only_the_requested_tail",
    ),
]

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, engine._interrupt)
    try:
        sys.exit(engine.main())
    except KeyboardInterrupt:
        print("Interrupted; the active source file was restored.", file=sys.stderr)
        sys.exit(130)
