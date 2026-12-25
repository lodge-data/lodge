"""End-to-end integration test for structured logging.

The unit tests in ``test_project_context.py`` +
``test_logging_formatters.py`` cover pieces in isolation: one
middleware + the contextvar, then the formatter with contextvars
set directly. This test composes the request middleware and an
authenticated tenant stamp, then asserts that a single
request produces a log line carrying all three fields in the
JSON payload — the exact contract the PR exists to deliver.

Uses a memory-handler attached to the root logger so we don't
have to capture stdout. Swapping in ``JSONFormatter`` on the
handler makes the assertion a direct JSON shape check.
"""

from __future__ import annotations

import json
import logging
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.middleware.correlation_id import CorrelationIdMiddleware
from backend.core.middleware.project_context import ProjectContextMiddleware
from backend.core.middleware.tenant_context import (
    TenantContextMiddleware,
    set_current_tenant_id,
)
from backend.core.observability.logging import (
    CorrelationIdFilter,
    JSONFormatter,
)

pytestmark = pytest.mark.unit


class _CapturingHandler(logging.Handler):
    """In-memory handler that stores formatted records for
    assertion. Attached to the root logger so it sees every
    log call that happens inside a request."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))


@pytest.fixture
def capture_logs():
    """Attach a JSONFormatter-backed capture handler to the
    root logger for the duration of the test. Detaches on
    teardown so other tests aren't polluted."""
    handler = _CapturingHandler()
    handler.setFormatter(JSONFormatter())
    handler.addFilter(CorrelationIdFilter())
    root = logging.getLogger()
    # Be permissive — some test environments set root above
    # INFO and would drop our probe line.
    original_level = root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(original_level)


def _build_app(probe_logger: logging.Logger, tenant_id: uuid.UUID | None = None) -> FastAPI:
    app = FastAPI()
    # Middleware registration order is INSIDE-OUT at dispatch
    # time: the last ``add_middleware`` wraps first. For the
    # contextvars to be set when the route handler runs, the
    # project/tenant middlewares must wrap AFTER correlation
    # (they'll unwrap after the handler returns).
    app.add_middleware(ProjectContextMiddleware)
    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/projects/{project_id}/probe")
    def probe(project_id: str):
        set_current_tenant_id(tenant_id)
        probe_logger.info("hello from inside the request")
        return {"ok": True}

    @app.get("/health")
    def health():
        probe_logger.info("hello from unscoped endpoint")
        return {"ok": True}

    return app


class TestEndToEndLogging:
    def test_all_three_fields_emitted_for_project_scoped_request(
        self, capture_logs: _CapturingHandler
    ) -> None:
        probe_logger = logging.getLogger("backend.tests.logging_integration")
        pid = uuid.uuid4()
        tid = uuid.uuid4()
        app = _build_app(probe_logger, tenant_id=tid)
        client = TestClient(app)
        res = client.get(
            f"/projects/{pid}/probe",
            headers={"X-Correlation-Id": "integration-probe-abc"},
        )
        assert res.status_code == 200

        # Find the record emitted by our probe logger.
        matches = [
            json.loads(r) for r in capture_logs.records if "hello from inside the request" in r
        ]
        assert len(matches) == 1
        payload = matches[0]
        assert payload["correlation_id"] == "integration-probe-abc"
        assert payload["tenant_id"] == str(tid)
        assert payload["project_id"] == str(pid)

    def test_unscoped_request_omits_tenant_and_project(
        self, capture_logs: _CapturingHandler
    ) -> None:
        """Regression guard on the "no bloat" invariant:
        non-project routes without an X-Tenant-Id header must
        NOT carry empty/null tenant_id/project_id keys in the
        JSON payload."""
        probe_logger = logging.getLogger("backend.tests.logging_integration")
        app = _build_app(probe_logger)
        client = TestClient(app)
        client.get(
            "/health",
            headers={"X-Correlation-Id": "integration-probe-unscoped"},
        )
        matches = [
            json.loads(r) for r in capture_logs.records if "hello from unscoped endpoint" in r
        ]
        assert len(matches) == 1
        payload = matches[0]
        assert payload["correlation_id"] == "integration-probe-unscoped"
        assert "tenant_id" not in payload
        assert "project_id" not in payload
