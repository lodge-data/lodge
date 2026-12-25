"""Unit tests for ApiCallMeteringMiddleware and the aggregate recorder behind it."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session, select

import backend.core.db.session as session_module
import backend.enterprise.middleware.api_call_metering as api_call_metering
from backend.api.deps import set_session_factory
from backend.config import settings
from backend.core.middleware.project_context import ProjectContextMiddleware
from backend.core.middleware.tenant_context import (
    TenantContextMiddleware,
    get_tenant_id,
    set_current_tenant_id,
    set_request_tenant_id,
    tenant_scope,
)
from backend.enterprise.middleware.api_call_metering import (
    SKIP_METHODS,
    SKIP_PATH_PREFIXES,
    ApiCallMeteringMiddleware,
    ApiCallRecorder,
)
from backend.models.projects.projects import Project
from backend.models.usage.events import UsageEvent
from backend.modules.metering import METRIC_API_CALLS
from backend.modules.metering.minute_totals import PeriodicFlush

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def restore_session_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "_session_factory", session_module._session_factory)


@pytest.fixture(autouse=True)
def recorder(monkeypatch: pytest.MonkeyPatch) -> ApiCallRecorder:
    """A recorder of this test's own; only shutdown flushes unless a test flushes."""

    fresh = ApiCallRecorder()
    monkeypatch.setattr(api_call_metering, "recorder", fresh)
    monkeypatch.setattr(api_call_metering, "FLUSH_INTERVAL_S", 3600.0)
    return fresh


@contextmanager
def _metering_on() -> Iterator[None]:
    prior = settings.metering_enabled
    settings.metering_enabled = True
    try:
        yield
    finally:
        settings.metering_enabled = prior


def _bind_session_factory(db_session: Session) -> Callable[[], Any]:
    """Reuse the test's savepoint-isolated session for every session the
    middleware opens; exiting it is a no-op (the fixture owns the rollback)."""

    class _Wrapped:
        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, *_: object) -> None:
            return None

    factory = lambda: _Wrapped()  # noqa: E731
    set_session_factory(factory)
    return factory


def _build_app() -> FastAPI:
    """A tiny app stacked like ``main.py``: Metering registered FIRST so it lands
    innermost, then Tenant + Project wrap it, so their contextvars are still set
    when Metering records."""
    app = FastAPI()
    app.add_middleware(ApiCallMeteringMiddleware)
    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(ProjectContextMiddleware)

    @app.get("/api/projects/{project_id}/workspace")
    def workspace(project_id: str) -> dict:
        return {"ok": True}

    @app.get("/api/something")
    def unscoped() -> dict:
        return {"ok": True}

    @app.get("/api/stamped")
    def stamped(request: Request) -> dict:
        tenant = request.headers.get("X-Test-Tenant-Id")
        if tenant is not None:
            set_request_tenant_id(request, uuid.UUID(tenant))
        return {"ok": True}

    @app.get("/api/admitted")
    def admitted(request: Request) -> dict:
        set_current_tenant_id(uuid.UUID(request.headers["X-Test-Tenant-Id"]))
        return {"ok": True}

    @app.get("/api/scoped-items")
    def scoped_items(request: Request) -> dict:
        if request.headers.get("X-Test-Tenant-Id"):
            set_request_tenant_id(request, uuid.UUID(request.headers["X-Test-Tenant-Id"]))
        original = get_tenant_id()
        for _ in range(3):
            with tenant_scope(None):
                set_current_tenant_id(uuid.uuid4())
                assert get_tenant_id() is not None
            assert get_tenant_id() == original
        return {"ok": True}

    @app.get("/health")
    def health() -> dict:
        return {"alive": True}

    @app.get("/metrics")
    def metrics() -> str:
        return "metrics"

    @app.get("/api/error")
    def error() -> dict:
        from fastapi import HTTPException

        raise HTTPException(status_code=503, detail="boom")

    return app


def _serve(app: FastAPI, *requests: tuple[str, str, dict[str, str]]) -> list[Any]:
    """Run the requests on one client; leaving it shuts the app down (and flushes)."""
    with _metering_on(), TestClient(app) as client:
        return [client.request(method, path, headers=headers) for method, path, headers in requests]


def _get(*paths: str, headers: dict[str, str] | None = None) -> list[tuple[str, str, dict]]:
    return [("GET", path, headers or {}) for path in paths]


def _events(session: Session) -> list[UsageEvent]:
    return list(session.scalars(select(UsageEvent)))


class TestRecordsInAggregate:
    def test_requests_of_one_route_land_in_one_row_with_their_count(
        self, db_session: Session
    ) -> None:
        _bind_session_factory(db_session)
        _serve(_build_app(), *_get("/api/something", "/api/something", "/api/something"))

        (event_row,) = _events(db_session)
        assert event_row.metric == METRIC_API_CALLS
        assert event_row.quantity == 3
        assert event_row.emitted_at.second == 0 and event_row.emitted_at.microsecond == 0

    def test_routes_methods_and_statuses_are_separate_rows(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        _serve(_build_app(), *_get("/api/something", "/api/error", "/api/something"))

        by_route = {(e.details or {})["route"]: e for e in _events(db_session)}
        assert by_route["/api/something"].quantity == 2
        assert by_route["/api/error"].quantity == 1
        assert by_route["/api/error"].details["status_code"] == 503  # type: ignore[index]

    def test_details_carry_route_template_not_resolved_path(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # ``details.route`` is ``/api/projects/{project_id}/workspace``, never the
        # resolved path with the UUID; the project id is its own column.
        _bind_session_factory(db_session)
        (res,) = _serve(_build_app(), *_get(f"/api/projects/{project.id}/workspace"))
        assert res.status_code == 200

        (event_row,) = _events(db_session)
        details = event_row.details
        assert details is not None
        assert details["route"] == "/api/projects/{project_id}/workspace"
        assert event_row.project_id == project.id
        assert str(project.id) not in details["route"]

    def test_details_carry_method_status_and_latency(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        (res,) = _serve(_build_app(), *_get("/api/error"))
        assert res.status_code == 503

        (event_row,) = _events(db_session)
        details = event_row.details
        assert details is not None
        assert details["method"] == "GET"
        assert details["status_code"] == 503
        assert details["aggregate"] == "minute"
        assert isinstance(details["latency_ms_total"], int)
        assert details["latency_ms_total"] >= 0

    def test_a_request_writes_nothing_until_the_flush(
        self, db_session: Session, recorder: ApiCallRecorder, engine: Any
    ) -> None:
        """The request path touches no database; the flush writes one statement."""
        _bind_session_factory(db_session)
        statements: list[str] = []

        def record(_conn, _cursor, statement, *_rest) -> None:
            statements.append(statement)

        app = _build_app()
        event.listen(engine, "before_cursor_execute", record)
        try:
            with _metering_on(), TestClient(app) as client:
                for _ in range(5):
                    client.get("/api/something")
                assert not [s for s in statements if "usage_events" in s]
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert len([s for s in statements if "usage_events" in s]) == 1
        assert _events(db_session)[0].quantity == 5


class TestTenantAndProjectScope:
    def test_records_tenant_id_from_authenticated_context(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        tenant = uuid.uuid4()
        _serve(_build_app(), *_get("/api/stamped", headers={"X-Test-Tenant-Id": str(tenant)}))

        (event_row,) = _events(db_session)
        assert event_row.tenant_id == tenant

    def test_project_admission_reaches_response_metering(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        tenant = uuid.uuid4()
        (response,) = _serve(
            _build_app(), *_get("/api/admitted", headers={"X-Test-Tenant-Id": str(tenant)})
        )
        assert response.status_code == 200
        (event_row,) = _events(db_session)
        assert event_row.tenant_id == tenant

    @pytest.mark.parametrize("scoped", [False, True])
    def test_item_scopes_preserve_request_metering(
        self, db_session: Session, scoped: bool
    ) -> None:
        _bind_session_factory(db_session)
        tenant = uuid.uuid4() if scoped else None
        headers = {"X-Test-Tenant-Id": str(tenant)} if tenant else {}
        (response,) = _serve(_build_app(), *_get("/api/scoped-items", headers=headers))
        assert response.status_code == 200
        (event_row,) = _events(db_session)
        assert event_row.tenant_id == tenant

    def test_records_null_tenant_when_header_absent(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        _serve(_build_app(), *_get("/api/something"))

        (event_row,) = _events(db_session)
        assert event_row.tenant_id is None

    def test_bogus_project_id_in_url_lands_at_tenant_scope(
        self, db_session: Session, project: Project
    ) -> None:
        # ProjectContextMiddleware takes UUIDs from URL paths without checking
        # the project exists. The write resolves the id against ``projects``, so
        # an unknown id lands as NULL and cannot fail the other buckets.
        _bind_session_factory(db_session)
        bogus = uuid.uuid4()
        _serve(
            _build_app(),
            *_get(f"/api/projects/{bogus}/workspace", f"/api/projects/{project.id}/workspace"),
        )

        rows = {e.project_id: e for e in _events(db_session)}
        assert set(rows) == {None, project.id}
        assert rows[None].quantity == 1 and rows[None].metric == METRIC_API_CALLS
        assert rows[project.id].quantity == 1


class TestFlush:
    def test_a_failed_flush_keeps_the_counts_for_the_next_one(
        self, db_session: Session, recorder: ApiCallRecorder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _bind_session_factory(db_session)
        recorder.add(
            tenant_id=None, project_id=None, route="/r", method="GET", status_code=200, elapsed_ms=3
        )

        original = session_module.get_control_session
        outage = {"on": True}

        def flaky() -> Session:
            if outage["on"]:
                raise RuntimeError("database unavailable")
            return original()

        monkeypatch.setattr(session_module, "get_control_session", flaky)
        with pytest.raises(RuntimeError):
            asyncio.run(recorder.flush())
        outage["on"] = False
        recorder.add(
            tenant_id=None, project_id=None, route="/r", method="GET", status_code=200, elapsed_ms=4
        )

        assert asyncio.run(recorder.flush()) == 1
        (event_row,) = _events(db_session)
        assert event_row.quantity == 2
        assert event_row.details["latency_ms_total"] == 7  # type: ignore[index]

    def test_a_flush_repeated_after_an_ambiguous_failure_writes_the_same_total(
        self, db_session: Session, recorder: ApiCallRecorder
    ) -> None:
        """The row holds the bucket's running total, so writing it twice adds nothing."""
        _bind_session_factory(db_session)
        for _ in range(4):
            recorder.add(
                tenant_id=None,
                project_id=None,
                route="/r",
                method="GET",
                status_code=200,
                elapsed_ms=1,
            )
        taken = recorder._totals.take_dirty()
        recorder._totals.restore(taken)
        asyncio.run(recorder.flush())
        # The commit succeeded but the caller never learned it: the same buckets again.
        recorder._totals.restore(taken)
        asyncio.run(recorder.flush())

        (event_row,) = _events(db_session)
        assert event_row.quantity == 4

    def test_later_requests_in_the_same_minute_update_the_same_row(
        self, db_session: Session, recorder: ApiCallRecorder
    ) -> None:
        _bind_session_factory(db_session)

        def one() -> None:
            recorder.add(
                tenant_id=None,
                project_id=None,
                route="/r",
                method="GET",
                status_code=200,
                elapsed_ms=1,
            )

        one()
        asyncio.run(recorder.flush())
        one()
        one()
        asyncio.run(recorder.flush())

        (event_row,) = _events(db_session)
        assert event_row.quantity == 3

    def test_the_flush_task_runs_without_the_creating_requests_tenant(self) -> None:
        """Row security stamps the ambient tenant; the flush writes every tenant's rows."""
        seen: list[Any] = []

        async def flush() -> None:
            seen.append(get_tenant_id())

        flusher = PeriodicFlush(flush, lambda: 0.01)

        async def scenario() -> None:
            set_current_tenant_id(uuid.uuid4())
            flusher.ensure_running()
            await asyncio.sleep(0.05)
            flusher.stop()

        asyncio.run(scenario())

        assert seen and all(tenant is None for tenant in seen)


class TestSkipFilters:
    def test_skips_health_endpoint(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        _serve(_build_app(), *_get("/health"))
        assert _events(db_session) == []

    def test_skips_metrics_endpoint(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        _serve(_build_app(), *_get("/metrics"))
        assert _events(db_session) == []

    def test_skips_healthz_liveness_and_readiness(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        app = _build_app()

        @app.get("/healthz/live")
        def liveness() -> dict:
            return {"alive": True}

        @app.get("/healthz/ready")
        def readiness() -> dict:
            return {"ready": True}

        _serve(app, *_get("/healthz/live", "/healthz/ready"))
        assert _events(db_session) == []

    def test_skips_options_preflight(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        _serve(_build_app(), ("OPTIONS", "/api/something", {}))
        assert _events(db_session) == []

    def test_skip_prefix_match_does_not_overreach(self, db_session: Session) -> None:
        # ``/health`` is skipped; ``/healthcheck-...`` (no slash boundary) is not.
        _bind_session_factory(db_session)
        app = _build_app()

        @app.get("/healthcheck-but-not-skipped")
        def almost() -> dict:
            return {"ok": True}

        _serve(app, *_get("/healthcheck-but-not-skipped"))
        assert len(_events(db_session)) == 1


class TestDisabled:
    def test_no_events_when_metering_disabled(self, db_session: Session) -> None:
        _bind_session_factory(db_session)
        with TestClient(_build_app()) as client:
            client.get("/api/something")
        assert _events(db_session) == []


class TestFailureIsolation:
    def test_metering_failure_does_not_break_request(
        self, db_session: Session, recorder: ApiCallRecorder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(**_kwargs: object) -> None:
            raise RuntimeError("simulated failure")

        monkeypatch.setattr(recorder, "add", boom)
        _bind_session_factory(db_session)
        (res,) = _serve(_build_app(), *_get("/api/something"))

        assert res.status_code == 200
        assert res.json() == {"ok": True}
        assert _events(db_session) == []


class TestSkipConfiguration:
    def test_skip_options_method_in_constant(self) -> None:
        # Removing it would double the volume on CORS-preflight-heavy clients.
        assert "OPTIONS" in SKIP_METHODS

    def test_skip_paths_pin(self) -> None:
        for required in ("/health", "/metrics", "/api/status"):
            assert required in SKIP_PATH_PREFIXES, required
