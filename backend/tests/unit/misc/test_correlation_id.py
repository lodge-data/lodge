"""Tests for the correlation ID middleware and its contextvar."""

from __future__ import annotations

import pytest

from backend.core.middleware.correlation_id import (
    _current_correlation_id,
    _sanitize,
    get_correlation_id,
)

pytestmark = pytest.mark.unit


class TestSanitize:
    def test_returns_none_for_none(self):
        assert _sanitize(None) is None

    def test_returns_none_for_empty(self):
        assert _sanitize("") is None
        assert _sanitize("   ") is None

    def test_strips_whitespace(self):
        assert _sanitize("  abc123  ") == "abc123"

    def test_accepts_plain_uuid(self):
        value = "a0000141-0000-4000-8000-000000000141"
        assert _sanitize(value) == value

    def test_rejects_overly_long(self):
        # Upper bound is 128 chars
        assert _sanitize("a" * 128) == "a" * 128
        assert _sanitize("a" * 129) is None

    def test_rejects_non_printable(self):
        assert _sanitize("abc\x00def") is None
        assert _sanitize("abc\ndef") is None

    def test_accepts_common_formats(self):
        assert _sanitize("req-123") == "req-123"
        assert _sanitize("trace_id:abcd1234") == "trace_id:abcd1234"


class TestContextVar:
    def test_default_is_none(self):
        # Clear any existing value by setting and resetting
        token = _current_correlation_id.set(None)
        try:
            assert get_correlation_id() is None
        finally:
            _current_correlation_id.reset(token)

    def test_set_and_get(self):
        token = _current_correlation_id.set("test-123")
        try:
            assert get_correlation_id() == "test-123"
        finally:
            _current_correlation_id.reset(token)

    def test_reset_clears_value(self):
        token = _current_correlation_id.set("value-1")
        _current_correlation_id.reset(token)
        assert get_correlation_id() is None
