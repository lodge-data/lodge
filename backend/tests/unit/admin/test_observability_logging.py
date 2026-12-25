"""Tests for the JSON log formatter.

Verifies that the formatter produces parseable JSON, includes the
expected top-level fields, captures `extra={...}` payloads, and
gracefully handles non-serializable values without raising.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import pytest

from backend.core.observability.logging import JSONFormatter, quiet_noisy_sdk_loggers

pytestmark = pytest.mark.unit


def _make_record(
    msg: str = "hello",
    level: int = logging.INFO,
    extra: dict | None = None,
) -> logging.LogRecord:
    record = logging.LogRecord(
        name="lodge.test",
        level=level,
        pathname="/tmp/test.py",
        lineno=42,
        msg=msg,
        args=(),
        exc_info=None,
    )
    if extra:
        for key, value in extra.items():
            setattr(record, key, value)
    return record


class TestJSONFormatter:
    def setup_method(self):
        self.formatter = JSONFormatter()

    def test_output_is_valid_json(self):
        record = _make_record()
        output = self.formatter.format(record)
        parsed = json.loads(output)
        assert isinstance(parsed, dict)

    def test_includes_top_level_fields(self):
        record = _make_record(msg="test message", level=logging.WARNING)
        parsed = json.loads(self.formatter.format(record))
        assert parsed["level"] == "WARNING"
        assert parsed["logger"] == "lodge.test"
        assert parsed["msg"] == "test message"
        assert "ts" in parsed

    def test_captures_extra_fields(self):
        record = _make_record(
            extra={"user_id": "abc123", "endpoint": "/api/foo", "duration_ms": 42}
        )
        parsed = json.loads(self.formatter.format(record))
        assert parsed["user_id"] == "abc123"
        assert parsed["endpoint"] == "/api/foo"
        assert parsed["duration_ms"] == 42

    def test_handles_non_serializable_extras(self):
        # datetime is not natively JSON-serializable; the formatter
        # should fall back to repr() rather than raising.
        record = _make_record(extra={"timestamp": datetime(2026, 4, 7, tzinfo=timezone.utc)})
        output = self.formatter.format(record)
        parsed = json.loads(output)
        assert "timestamp" in parsed
        assert "2026" in str(parsed["timestamp"])

    def test_excludes_reserved_logrecord_attrs(self):
        record = _make_record()
        parsed = json.loads(self.formatter.format(record))
        # These are reserved LogRecord attrs that shouldn't bleed into output
        assert "args" not in parsed
        assert "filename" not in parsed
        assert "pathname" not in parsed
        assert "msecs" not in parsed

    def test_includes_exception_info(self):
        try:
            raise ValueError("boom")
        except ValueError:
            import sys

            exc_info = sys.exc_info()
        record = _make_record()
        record.exc_info = exc_info
        parsed = json.loads(self.formatter.format(record))
        assert "exc_info" in parsed
        assert "ValueError" in parsed["exc_info"]
        assert "boom" in parsed["exc_info"]

    def test_message_with_args_is_formatted(self):
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="x.py",
            lineno=1,
            msg="processed %d items in %s",
            args=(42, "0.5s"),
            exc_info=None,
        )
        parsed = json.loads(self.formatter.format(record))
        assert parsed["msg"] == "processed 42 items in 0.5s"


def test_quiet_noisy_sdk_loggers_drops_azure_request_dumps_but_keeps_warnings():
    sdk = logging.getLogger("azure.core.pipeline.policies.http_logging_policy")
    previous = sdk.level
    try:
        sdk.setLevel(logging.NOTSET)
        quiet_noisy_sdk_loggers()
        assert not sdk.isEnabledFor(logging.INFO)
        assert sdk.isEnabledFor(logging.WARNING)
    finally:
        sdk.setLevel(previous)


def test_compact_dramatiq_skip_logs_renders_actor_and_id_not_arguments():
    import dramatiq

    from backend.core.observability.logging import compact_dramatiq_skip_logs

    compact_dramatiq_skip_logs()
    compact_dramatiq_skip_logs()
    worker_logger = logging.getLogger("dramatiq.worker.WorkerThread")
    message = dramatiq.Message(
        queue_name="default",
        actor_name="refresh_summary_projection",
        args=({"property_names": ["x"] * 500},),
        kwargs={},
        options={},
    )
    record = worker_logger.makeRecord(
        worker_logger.name,
        logging.WARNING,
        __file__,
        1,
        "Message %s was skipped.",
        (message,),
        None,
    )
    assert all(f.filter(record) for f in worker_logger.filters)
    assert (
        record.getMessage()
        == f"Message refresh_summary_projection({message.message_id}) was skipped."
    )
    assert (
        sum(type(f).__name__ == "_CompactSkippedMessageFilter" for f in worker_logger.filters) == 1
    )

    other = worker_logger.makeRecord(
        worker_logger.name,
        logging.ERROR,
        __file__,
        1,
        "Failed to process message %s",
        (message,),
        None,
    )
    assert all(f.filter(other) for f in worker_logger.filters)
    assert "property_names" in other.getMessage()
