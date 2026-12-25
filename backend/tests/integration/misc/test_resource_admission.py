"""Exercise reservation and funding decisions against the real database."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.admission import AdmissionRefused, committed_usage, reserve, settle

pytestmark = pytest.mark.integration
SINCE = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _member(session: Session, tenant_id: uuid.UUID) -> uuid.UUID:
    member = User(
        email=f"member-{uuid.uuid4().hex}@example.com", display_name="Test", tenant_id=tenant_id
    )
    session.add(member)
    session.flush()
    return member.id


@pytest.mark.parametrize("tenant_status", ["suspended", "deleted"])
def test_inactive_tenant_preserves_usage_and_allows_cleanup_only(db_session, tenant_status):
    from backend.modules.metering.resources import admit_resources, resource_status

    tenant = Tenant(
        name="Deleted tenant",
        slug="deleted-usage",
        status=tenant_status,
        deleted_at=SINCE if tenant_status == "deleted" else None,
        settings_json={
            "resources": {
                "allowances": [
                    {"metric": "storage_operations", "limit": 0},
                ]
            }
        },
    )
    db_session.add(tenant)
    db_session.flush()
    arguments = dict(
        tenant_id=tenant.id,
        project_id=None,
        quantities={"storage_operations": 1},
        operation_id=uuid.uuid4(),
        kind="operation",
    )
    with pytest.raises(AdmissionRefused, match="tenant_unavailable"):
        admit_resources(db_session, **arguments)
    rows = admit_resources(db_session, **arguments, enforce=False)
    assert len(rows) == 1
    settle(db_session, admission_id=rows[0].id, tenant_id=tenant.id, actual=1)
    status = next(
        row
        for row in resource_status(db_session, tenant.id)
        if row["metric"] == "storage_operations"
    )
    assert status["used"] == 1


def test_reservations_block_parallel_work_and_allow_complete_overrun(db_session: Session):
    tenant_id = uuid.uuid4()
    row = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=80,
        limit=100,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    with pytest.raises(AdmissionRefused):
        reserve(
            db_session,
            tenant_id=tenant_id,
            metric="compute_ms",
            quantity=30,
            limit=100,
            since=SINCE,
            operation_id=uuid.uuid4(),
        )
    settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=120)
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=SINCE) == (
        120,
        0,
    )
    with pytest.raises(AdmissionRefused):
        reserve(
            db_session,
            tenant_id=tenant_id,
            metric="compute_ms",
            quantity=1,
            limit=100,
            since=SINCE,
            operation_id=uuid.uuid4(),
        )


def test_uncertain_work_keeps_capacity_and_settlement_is_idempotent(db_session: Session):
    tenant_id = uuid.uuid4()
    row = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="api_calls",
        quantity=1,
        limit=1,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=None, failed=True)
    assert committed_usage(db_session, tenant_id=tenant_id, metric="api_calls", since=SINCE) == (
        0,
        1,
    )
    settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=1)
    settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=1)
    assert committed_usage(db_session, tenant_id=tenant_id, metric="api_calls", since=SINCE) == (
        1,
        0,
    )
    with pytest.raises(ValueError):
        settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=2)


def test_duplicate_attempt_is_refused(db_session: Session):
    attempt = uuid.uuid4()
    reserve(
        db_session,
        tenant_id=None,
        metric="api_calls",
        quantity=1,
        limit=None,
        since=SINCE,
        operation_id=attempt,
    )
    with pytest.raises(AdmissionRefused, match="duplicate_attempt"):
        reserve(
            db_session,
            tenant_id=None,
            metric="api_calls",
            quantity=1,
            limit=None,
            since=SINCE,
            operation_id=attempt,
        )


@pytest.mark.parametrize("metric,limit", [("api_calls", 1), ("egress_bytes", 8)])
def test_authenticated_stream_finishes_then_next_request_is_refused(
    db_session, monkeypatch, metric, limit
):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from starlette.responses import StreamingResponse

    from backend.api.auth import memberships
    from backend.api.auth.dependencies import get_auth_provider, get_current_user
    from backend.core.auth.base import AuthUser
    from backend.core.middleware import resource_metering
    from backend.core.middleware.tenant_context import TenantContextMiddleware

    tenant = Tenant(
        name="HTTP budget",
        slug=f"http-{metric}",
        settings_json={
            "resources": {"allowances": [{"metric": metric, "period": "monthly", "limit": limit}]}
        },
    )
    db_session.add(tenant)
    db_session.flush()
    tenant_id = tenant.id
    member_id = _member(db_session, tenant_id)

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(resource_metering, "get_control_session", session_scope)
    monkeypatch.setattr(memberships, "get_control_session", session_scope)

    async def authenticate(token):
        return AuthUser(
            user_id=str(member_id),
            email="test@example.com",
            display_name="Test",
            tenant_id=tenant_id,
        )

    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    app.dependency_overrides[get_auth_provider] = lambda: SimpleNamespace(
        validate_access_token=authenticate
    )
    executions = []
    payload = "complete response " * 200

    @app.get("/api/test-stream")
    async def stream(user=Depends(get_current_user)):
        executions.append(user.tenant_id)

        async def chunks():
            yield payload[:10]
            yield payload[10:]

        return StreamingResponse(chunks())

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test"}
        # Naming someone else's organization is refused before anything is charged.
        elsewhere = client.get(
            "/api/test-stream", headers={**headers, "X-Tenant-Id": str(uuid.uuid4())}
        )
        assert elsewhere.status_code == 403
        assert executions == []
        first = client.get("/api/test-stream", headers=headers)
        assert first.status_code == 200
        assert first.text == payload
        second = client.get("/api/test-stream", headers=headers)
        assert second.status_code == 429
        assert second.json()["detail"]["metric"] == metric
    assert executions == [tenant_id]
    used, pending = committed_usage(db_session, tenant_id=tenant_id, metric=metric, since=SINCE)
    assert used == (1 if metric == "api_calls" else len(payload.encode()))
    assert pending == 0


def _admission_app(db_session, monkeypatch, *, resources=None, control_session=None):
    """An authenticated app behind the real metering middleware, for one tenant."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    from fastapi import Depends, FastAPI

    from backend.api.auth import memberships
    from backend.api.auth.dependencies import get_auth_provider, get_current_user
    from backend.core.auth.base import AuthUser
    from backend.core.middleware import resource_metering
    from backend.core.middleware.tenant_context import TenantContextMiddleware

    tenant = Tenant(
        name="Admission responses",
        slug=f"admission-{uuid.uuid4().hex[:8]}",
        settings_json={"resources": resources or {}},
    )
    db_session.add(tenant)
    db_session.flush()
    tenant_id = tenant.id
    member_id = _member(db_session, tenant_id)

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(resource_metering, "get_control_session", control_session or session_scope)
    monkeypatch.setattr(memberships, "get_control_session", session_scope)

    async def authenticate(token):
        return AuthUser(
            user_id=str(member_id),
            email="test@example.com",
            display_name="Test",
            tenant_id=tenant_id,
        )

    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    app.dependency_overrides[get_auth_provider] = lambda: SimpleNamespace(
        validate_access_token=authenticate
    )

    @app.get("/api/test-read")
    async def read(user=Depends(get_current_user)):
        return {"ok": True}

    return app


def test_concurrency_refusal_tells_the_client_when_to_retry(db_session, monkeypatch):
    from fastapi.testclient import TestClient

    app = _admission_app(db_session, monkeypatch, resources={"max_concurrent_requests": 0})

    with TestClient(app) as client:
        refused = client.get("/api/test-read", headers={"Authorization": "Bearer test"})

    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "1"
    assert refused.json()["detail"]["code"] == "concurrency_exhausted"
    assert "Retry shortly" in refused.json()["detail"]["message"]


def test_exhausted_allowance_does_not_invite_an_immediate_retry(db_session, monkeypatch):
    from fastapi.testclient import TestClient

    app = _admission_app(
        db_session,
        monkeypatch,
        resources={"allowances": [{"metric": "api_calls", "period": "monthly", "limit": 0}]},
    )

    with TestClient(app) as client:
        refused = client.get("/api/test-read", headers={"Authorization": "Bearer test"})

    assert refused.status_code == 429
    assert "retry-after" not in refused.headers
    assert refused.json()["detail"]["code"] == "allowance_exhausted"


@pytest.mark.parametrize("failure", ["pool", "lock"])
def test_admission_that_cannot_run_is_a_retryable_503_not_a_500(db_session, monkeypatch, failure):
    from contextlib import contextmanager

    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    error = (
        PoolTimeoutError("QueuePool limit of size 5 overflow 5 reached")
        if failure == "pool"
        else OperationalError("SET LOCAL lock_timeout", {}, Exception("lock timeout"))
    )

    @contextmanager
    def unavailable():
        raise error
        yield

    app = _admission_app(db_session, monkeypatch, control_session=unavailable)

    with TestClient(app) as client:
        refused = client.get("/api/test-read", headers={"Authorization": "Bearer test"})

    assert refused.status_code == 503
    assert refused.headers["retry-after"] == "1"
    assert "pool" not in refused.text.lower(), "pool statistics stay in the log"


def test_concurrent_connections_cannot_both_take_last_request(engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import delete

    from backend.models.usage.admissions import UsageAdmission, UsageBalance

    tenant_id = uuid.uuid4()
    barrier = Barrier(2)

    def try_admission():
        with Session(engine) as session:
            barrier.wait(timeout=10)
            try:
                reserve(
                    session,
                    tenant_id=tenant_id,
                    metric="api_calls",
                    quantity=1,
                    limit=1,
                    since=SINCE,
                    operation_id=uuid.uuid4(),
                )
                session.commit()
                return True
            except AdmissionRefused:
                session.rollback()
                return False

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lambda _: try_admission(), range(2))) == [False, True]
    finally:
        with Session(engine) as session:
            session.execute(delete(UsageAdmission).where(UsageAdmission.tenant_id == tenant_id))
            session.execute(delete(UsageBalance).where(UsageBalance.scope == str(tenant_id)))
            session.commit()


def test_exhausted_deployment_keeps_capacity_settings_but_not_paid_admin_work(
    db_session, monkeypatch
):
    from contextlib import contextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.config import settings
    from backend.core.middleware import resource_metering

    monkeypatch.setattr(
        settings,
        "deployment_resource_limits",
        {
            "allowances": [{"metric": "api_calls", "limit": 0}],
        },
    )

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(resource_metering, "get_control_session", session_scope)
    app = FastAPI()
    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    executions = []

    @app.api_route("/{path:path}", methods=["GET", "PATCH", "POST", "PUT"])
    def action(path: str):
        executions.append(path)
        return {"ok": True}

    with TestClient(app) as client:
        settings_path = f"api/admin/tenants/{uuid.uuid4()}/settings"
        assert client.get("/api/admin/config").status_code == 200
        assert client.patch("/api/admin/config", json={}).status_code == 200
        assert client.get("/api/admin/tenants").status_code == 200
        assert client.put(f"/{settings_path}", json={}).status_code == 200
        assert client.get("/healthz/live").status_code == 200
        assert client.get("/healthz/ready").status_code == 200
        assert client.post("/api/admin/model-jobs").status_code == 429
        assert client.get("/api/admin/expensive-export").status_code == 429
    assert executions == [
        "api/admin/config",
        "api/admin/config",
        "api/admin/tenants",
        settings_path,
        "healthz/live",
        "healthz/ready",
    ]


def test_reconciliation_requires_evidence_and_preserves_tenant_scope(db_session, monkeypatch):
    from backend.modules.metering import reconcile as recovery

    tenant_id = uuid.uuid4()
    row = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=10,
        limit=20,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    events = []
    monkeypatch.setattr(recovery, "record_event", lambda **kwargs: events.append(kwargs))
    with pytest.raises(ValueError, match="evidence"):
        recovery.reconcile(
            db_session,
            tenant_id=tenant_id,
            admission_id=row.id,
            operator="operator@example.com",
            evidence="",
            actual=5,
        )
    assert row.actual is None
    from sqlalchemy.exc import NoResultFound

    with pytest.raises(NoResultFound):
        recovery.reconcile(
            db_session,
            tenant_id=uuid.uuid4(),
            admission_id=row.id,
            operator="operator@example.com",
            evidence="Worker has exited",
            actual=5,
        )
    recovery.reconcile(
        db_session,
        tenant_id=tenant_id,
        admission_id=row.id,
        operator="operator@example.com",
        evidence="Worker exit and runtime verified",
        actual=5,
    )
    assert row.actual == 5
    assert events[0]["required"] is True
    assert events[0]["details"]["evidence"] == "Worker exit and runtime verified"
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=SINCE) == (
        5,
        0,
    )


def test_deployment_limit_is_shared_across_tenants_and_rolls_back_partial_admission(
    db_session, monkeypatch
):
    from backend.config import settings
    from backend.modules.metering.resources import admit_scoped_resources

    monkeypatch.setattr(
        settings,
        "deployment_resource_limits",
        {"allowances": [{"metric": "api_calls", "limit": 1, "period": "monthly"}]},
    )
    tenants = [
        Tenant(
            name=f"Aggregate {i}",
            slug=f"aggregate-{i}",
            settings_json={"resources": {"allowances": [{"metric": "api_calls", "limit": 10}]}},
        )
        for i in range(2)
    ]
    db_session.add_all(tenants)
    db_session.flush()
    first = admit_scoped_resources(
        db_session,
        tenant_id=tenants[0].id,
        project_id=None,
        quantities={"api_calls": 1},
        operation_id=uuid.uuid4(),
        kind="request",
    )
    assert {row.tenant_id for row in first} == {None, tenants[0].id}
    with pytest.raises(AdmissionRefused):
        admit_scoped_resources(
            db_session,
            tenant_id=tenants[1].id,
            project_id=None,
            quantities={"api_calls": 1},
            operation_id=uuid.uuid4(),
            kind="request",
        )
    assert committed_usage(
        db_session, tenant_id=tenants[1].id, metric="api_calls", since=SINCE
    ) == (0, 0)


def test_storage_operations_block_new_reads_but_allow_cleanup(db_session, monkeypatch, tmp_path):
    from contextlib import contextmanager

    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.metering import operation
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.object_storage.metering import MeteredStorageBackend

    tenant = Tenant(
        name="Storage operations",
        slug="storage-operations",
        settings_json={"resources": {"allowances": [{"metric": "storage_operations", "limit": 1}]}},
    )
    db_session.add(tenant)
    db_session.flush()

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(operation, "get_control_session", session_scope)
    inner = LocalFilesystemBackend(tmp_path)
    storage = MeteredStorageBackend(inner)
    with tenant_scope(tenant.id):
        storage.put("complete", b"complete data")
        with pytest.raises(AdmissionRefused):
            storage.get("complete")
        storage.delete("complete")
    assert not inner.exists("complete")


def test_database_capacity_blocks_new_worker_jobs(db_session, monkeypatch):
    from backend.config import settings
    from backend.modules.metering import record_usage
    from backend.modules.metering.resources import admit_scoped_resources

    tenant = Tenant(
        name="Database capacity",
        slug="database-capacity",
        settings_json={
            "resources": {
                "allowances": [{"metric": "database_bytes", "limit": 100, "period": "total"}]
            }
        },
    )
    db_session.add(tenant)
    db_session.flush()
    monkeypatch.setattr(settings, "deployment_resource_limits", {"allowances": []})
    record_usage(db_session, tenant_id=tenant.id, metric="database_bytes", quantity=100)
    db_session.flush()

    with pytest.raises(AdmissionRefused) as exc:
        admit_scoped_resources(
            db_session,
            tenant_id=tenant.id,
            project_id=None,
            quantities={"compute_ms": 1},
            operation_id=uuid.uuid4(),
            kind="job",
        )
    assert exc.value.metric == "database_bytes"


def test_database_capacity_fails_closed_without_a_sample(db_session, monkeypatch):
    from backend.config import settings
    from backend.modules.metering.resources import admit_scoped_resources

    tenant = Tenant(
        name="Unsampled database capacity",
        slug="unsampled-database-capacity",
        settings_json={
            "resources": {
                "allowances": [{"metric": "database_bytes", "limit": 100, "period": "total"}]
            }
        },
    )
    db_session.add(tenant)
    db_session.flush()
    monkeypatch.setattr(settings, "deployment_resource_limits", {"allowances": []})

    with pytest.raises(AdmissionRefused) as exc:
        admit_scoped_resources(
            db_session,
            tenant_id=tenant.id,
            project_id=None,
            quantities={"compute_ms": 1},
            operation_id=uuid.uuid4(),
            kind="job",
        )
    assert exc.value.reason == "usage_unavailable"


def test_tenant_admissions_are_shared_across_project_branches(db_session):
    from backend.core.ontology.branch_scope import selected_branch_scope

    tenant_id, project_id = uuid.uuid4(), uuid.uuid4()
    with selected_branch_scope(uuid.uuid4()):
        row = reserve(
            db_session,
            tenant_id=tenant_id,
            project_id=project_id,
            metric="api_calls",
            quantity=1,
            limit=1,
            since=SINCE,
            operation_id=uuid.uuid4(),
        )
        db_session.flush()
        assert row.details["project_id"] == str(project_id)
    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(AdmissionRefused):
            reserve(
                db_session,
                tenant_id=tenant_id,
                project_id=project_id,
                metric="api_calls",
                quantity=1,
                limit=1,
                since=SINCE,
                operation_id=uuid.uuid4(),
            )
        settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=1)


def _advisory_locks_held(session: Session) -> int:
    from sqlalchemy import text

    return int(
        session.execute(
            text(
                "SELECT count(*) FROM pg_locks "
                "WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
            )
        ).scalar()
        or 0
    )


def test_counting_takes_no_deployment_wide_lock_but_deciding_still_does(db_session: Session):
    """A reservation with no limit and a settlement only move counters; the
    balance row's lock keeps them exact. Only a decision against a limit
    serialises the deployment."""
    tenant_id = uuid.uuid4()
    unlimited = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=5,
        limit=None,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    assert _advisory_locks_held(db_session) == 0
    settle(db_session, admission_id=unlimited.id, tenant_id=tenant_id, actual=5)
    assert _advisory_locks_held(db_session) == 0
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=SINCE) == (
        5,
        0,
    )

    reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=1,
        limit=100,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    assert _advisory_locks_held(db_session) == 1
