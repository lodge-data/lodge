"""Tests for JSONFormatter + TextFormatter correlation-ID handling.

Both formatters must surface the active request's correlation ID so
operators can `grep <id>` through logs in either format. Previously
only JSONFormatter did this, leaving plain-text deployments unable to
trace requests at all.
"""

from __future__ import annotations

import json
import logging

import pytest

from backend.core.middleware.correlation_id import _current_correlation_id
from backend.core.observability.logging import (
    CorrelationIdFilter,
    JSONFormatter,
    TextFormatter,
)

pytestmark = pytest.mark.unit


def _make_record(msg: str = "hello world") -> logging.LogRecord:
    return logging.LogRecord(
        name="backend.api.example",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=(),
        exc_info=None,
    )


class TestCorrelationIdFilter:
    def test_sets_dash_when_no_context(self):
        record = _make_record()
        token = _current_correlation_id.set(None)
        try:
            CorrelationIdFilter().filter(record)
            assert record.correlation_id == "-"
        finally:
            _current_correlation_id.reset(token)

    def test_sets_real_id_when_context_present(self):
        record = _make_record()
        token = _current_correlation_id.set("req-abc-123")
        try:
            CorrelationIdFilter().filter(record)
            assert record.correlation_id == "req-abc-123"
        finally:
            _current_correlation_id.reset(token)

    def test_returns_true_so_record_is_kept(self):
        """A filter that returns False would drop the record entirely."""
        record = _make_record()
        assert CorrelationIdFilter().filter(record) is True


class TestTextFormatter:
    def _format_with_cid(self, cid: str | None) -> str:
        record = _make_record("pipeline started")
        # The filter must run first so the format string can reference
        # %(correlation_id)s without a KeyError.
        token = _current_correlation_id.set(cid)
        try:
            CorrelationIdFilter().filter(record)
            return TextFormatter().format(record)
        finally:
            _current_correlation_id.reset(token)

    def test_includes_correlation_id_in_brackets(self):
        out = self._format_with_cid("req-xyz-999")
        assert "[req-xyz-999]" in out
        assert "pipeline started" in out

    def test_shows_dash_when_no_correlation_id(self):
        out = self._format_with_cid(None)
        assert "[-]" in out
        assert "pipeline started" in out

    def test_includes_logger_name(self):
        out = self._format_with_cid("x")
        assert "backend.api.example" in out

    def test_includes_level(self):
        out = self._format_with_cid("x")
        assert "INFO" in out


class TestJSONFormatterCorrelationId:
    """JSON format already had correlation_id support; verify we didn't
    break it when we extracted the helper and added the filter."""

    def _format_json(self, cid: str | None) -> dict:
        record = _make_record("structured hello")
        token = _current_correlation_id.set(cid)
        try:
            CorrelationIdFilter().filter(record)
            raw = JSONFormatter().format(record)
        finally:
            _current_correlation_id.reset(token)
        return json.loads(raw)

    def test_includes_correlation_id_when_set(self):
        payload = self._format_json("req-json-1")
        assert payload["correlation_id"] == "req-json-1"

    def test_omits_correlation_id_when_not_set(self):
        """Contract preserved from the original JSONFormatter: when there
        is no request context, the field should be absent (not "-").
        The CorrelationIdFilter sets record.correlation_id = "-" but the
        JSON formatter must not leak that placeholder into output."""
        payload = self._format_json(None)
        assert "correlation_id" not in payload

    def test_preserves_standard_fields(self):
        payload = self._format_json("x")
        assert payload["level"] == "INFO"
        assert payload["logger"] == "backend.api.example"
        assert payload["msg"] == "structured hello"


class TestJSONFormatterTenantAndProject:
    """tenant_id + project_id contextvars land as
    top-level fields in the JSON payload when set, and are
    absent otherwise."""

    def _format_with_context(
        self,
        *,
        cid: str | None = None,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> dict:
        import uuid as _uuid

        from backend.core.middleware.project_context import (
            _current_project_id,
        )
        from backend.core.middleware.tenant_context import (
            _current_tenant_id,
        )

        record = _make_record("context probe")
        tokens = []
        tokens.append(_current_correlation_id.set(cid))
        tokens.append(_current_tenant_id.set(_uuid.UUID(tenant_id) if tenant_id else None))
        tokens.append(_current_project_id.set(_uuid.UUID(project_id) if project_id else None))
        try:
            CorrelationIdFilter().filter(record)
            raw = JSONFormatter().format(record)
        finally:
            _current_correlation_id.reset(tokens[0])
            _current_tenant_id.reset(tokens[1])
            _current_project_id.reset(tokens[2])
        return json.loads(raw)

    def test_includes_tenant_and_project_when_set(self):
        tid = "11111111-2222-3333-4444-555555555555"
        pid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        payload = self._format_with_context(cid="c1", tenant_id=tid, project_id=pid)
        assert payload["tenant_id"] == tid
        assert payload["project_id"] == pid
        assert payload["correlation_id"] == "c1"

    def test_omits_fields_when_unset(self):
        """Out-of-request-context logs must NOT carry empty
        tenant_id/project_id keys — that's just bloat for
        every worker + cron log line."""
        payload = self._format_with_context()
        assert "tenant_id" not in payload
        assert "project_id" not in payload
        assert "correlation_id" not in payload

    def test_only_project_set(self):
        """Not every project-scoped request carries a tenant
        id (header optional, URL path is the source of truth
        for project). The two fields are independent."""
        pid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        payload = self._format_with_context(project_id=pid)
        assert payload["project_id"] == pid
        assert "tenant_id" not in payload
