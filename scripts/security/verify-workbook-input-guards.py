#!/usr/bin/env python3
"""Verify workbook input limits with behavioral mutations."""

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

source = "backend/core/middleware/workbook_request_limits.py"
tests = "backend/tests/unit/tabular/test_workbook_request_limits.py"
engine.CASES = [
    (
        "method-scope",
        source,
        'and scope["method"] == "POST"',
        "",
        f"{tests}::test_other_methods_are_left_to_the_route",
    ),
    (
        "workbook-route",
        source,
        'or _WORKBOOK_ACTION.fullmatch(scope["path"]) is not None',
        "or False",
        f"{tests}::test_content_length_refuses_without_reading_or_calling_app",
    ),
    (
        "capability-route",
        source,
        'scope["path"].rstrip("/") == "/api/app-workspaces/capabilities"',
        "False",
        f"{tests}::test_content_length_refuses_without_reading_or_calling_app",
    ),
    (
        "content-length",
        source,
        "if len(length) > len(maximum) or (len(length) == len(maximum) and length > maximum):",
        "if False:",
        f"{tests}::test_content_length_refuses_without_reading_or_calling_app",
    ),
    (
        "invalid-content-length",
        source,
        "if len(lengths) > 1 or (lengths and not lengths[0].isdigit()):",
        "if False:",
        f"{tests}::test_invalid_content_length_is_rejected",
    ),
    (
        "streamed-length",
        source,
        "if len(data) + len(chunk) > _MAX_BODY_BYTES:",
        "if False:",
        f"{tests}::test_streamed_body_refuses_before_calling_app_even_with_forged_length",
    ),
    (
        "fragment-count",
        source,
        "if messages > _MAX_BODY_MESSAGES:",
        "if False:",
        f"{tests}::test_excessively_fragmented_body_is_refused_without_calling_app",
    ),
    (
        "body-deadline",
        source,
        "asyncio.timeout(_BODY_SECONDS)",
        "asyncio.timeout(None)",
        f"{tests}::test_slow_body_times_out_and_returns_the_slot",
    ),
    (
        "concurrency",
        source,
        "await self._slots.acquire()",
        "await asyncio.sleep(0)",
        f"{tests}::test_busy_limit_does_not_enter_app_and_slot_is_returned",
    ),
    (
        "admission-deadline",
        source,
        "asyncio.timeout(_ADMISSION_SECONDS)",
        "asyncio.timeout(None)",
        f"{tests}::test_admission_wait_has_a_deadline",
    ),
    (
        "disconnect",
        source,
        'if message["type"] == "http.disconnect":',
        "if False:",
        f"{tests}::test_client_disconnect_during_body_read_releases_the_slot",
    ),
    (
        "cancellation-release",
        source,
        "self._slots.release()",
        "pass",
        f"{tests}::test_cancellation_during_body_read_releases_the_slot",
    ),
    (
        "body-fidelity",
        source,
        "data.extend(chunk)",
        "pass",
        f"{tests}::test_accepted_body_replays_all_bytes_without_changing_them",
    ),
    (
        "production-registration",
        "backend/main.py",
        "app.add_middleware(WorkbookRequestLimitMiddleware)",
        "pass",
        f"{tests}::test_production_app_rejects_a_large_body_before_parsing",
    ),
    (
        "production-order",
        "backend/main.py",
        "app.add_middleware(ResourceMeteringMiddleware)\n"
        "app.add_middleware(WorkbookRequestLimitMiddleware)",
        "app.add_middleware(WorkbookRequestLimitMiddleware)\n"
        "app.add_middleware(ResourceMeteringMiddleware)",
        f"{tests}::test_production_installs_guard_before_routes_parse_bodies",
    ),
]

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, engine._interrupt)
    try:
        sys.exit(engine.main())
    except KeyboardInterrupt:
        print("Interrupted; the active source file was restored.", file=sys.stderr)
        sys.exit(130)
