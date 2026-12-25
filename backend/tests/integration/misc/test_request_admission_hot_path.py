"""Request admission: no tenant lock, no per-request rows, exact totals, bounded allowances."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import delete, event
from sqlmodel import Session, select
from starlette.responses import StreamingResponse

from backend.api.auth import memberships
from backend.api.auth.dependencies import get_auth_provider, get_current_user
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.middleware import resource_metering
from backend.core.middleware.tenant_context import TenantContextMiddleware
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission, UsageBalance
from backend.modules.metering import request_admission, request_usage
from backend.modules.metering.admission import committed_usage
from backend.modules.metering.invoices import _settled
from backend.modules.metering.request_admission import admission

pytestmark = pytest.mark.integration
EPOCH = datetime(2020, 1, 1, tzinfo=timezone.utc)
FAR = datetime(2100, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def redis_server(monkeypatch, tmp_path):
    binary = shutil.which("redis-server")
    if binary is None:
        pytest.skip("redis-server is not installed")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [binary, "--port", str(port), "--save", "", "--dir", str(tmp_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.1)
    url = f"redis://127.0.0.1:{port}/0"
    monkeypatch.setattr(settings, "redis_url", url)
    yield url
    process.terminate()
    process.wait(timeout=10)


def member_id(tenant_id: uuid.UUID) -> uuid.UUID:
    """The one member ``committed`` gives each tenant it makes."""
    return uuid.uuid5(tenant_id, "member")


@pytest.fixture
def committed(engine, monkeypatch):
    """Real, committed sessions for admission, and cleanup of what a test wrote."""
    monkeypatch.setattr(resource_metering, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(memberships, "get_control_session", lambda: Session(engine))
    created: list[uuid.UUID] = []

    def make(resources: dict | None = None, *, status: str = "active") -> uuid.UUID:
        with Session(engine) as session:
            tenant = Tenant(
                name="Hot path",
                slug=f"hot-{uuid.uuid4().hex[:10]}",
                status=status,
                deleted_at=datetime.now(timezone.utc) if status == "deleted" else None,
                settings_json={"resources": resources if resources is not None else {}},
            )
            session.add(tenant)
            session.flush()
            session.add(
                User(
                    id=member_id(tenant.id),
                    email=f"{tenant.slug}@example.com",
                    display_name="Visitor",
                    tenant_id=tenant.id,
                )
            )
            session.commit()
            created.append(tenant.id)
            return tenant.id

    yield make
    with Session(engine) as session:
        for tenant_id in created:
            session.execute(delete(UsageAdmission).where(UsageAdmission.tenant_id == tenant_id))
            session.execute(delete(UsageBalance).where(UsageBalance.scope == str(tenant_id)))
            session.execute(delete(User).where(User.id == member_id(tenant_id)))
            session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        session.execute(delete(UsageAdmission).where(UsageAdmission.tenant_id.is_(None)))
        session.execute(delete(UsageBalance).where(UsageBalance.scope == "deployment"))
        session.commit()


def build_app(
    tenant_id: uuid.UUID, handler_delay: float = 0.0, *, api_key: bool = False
) -> FastAPI:
    """An app one member calls, signed in or, with ``api_key``, through a key.

    Sign-in already refuses a person whose only organization is inactive. A key
    is bound to its organization, so for keys admission makes that refusal.
    """

    async def authenticate(token):
        return AuthUser(
            user_id=str(member_id(tenant_id)),
            email="visitor@example.com",
            display_name="Visitor",
            tenant_id=tenant_id,
            granted_scopes=["project.read"] if api_key else None,
        )

    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    app.dependency_overrides[get_auth_provider] = lambda: SimpleNamespace(
        validate_access_token=authenticate
    )
    app.state.entered = 0

    @app.get("/api/read")
    async def read(user=Depends(get_current_user)):
        app.state.entered += 1
        if handler_delay:
            await asyncio.sleep(handler_delay)
        return {"ok": True}

    @app.get("/api/boom")
    async def boom(user=Depends(get_current_user)):
        raise RuntimeError("handler failure")

    @app.get("/api/stream")
    async def stream(user=Depends(get_current_user)):
        async def chunks():
            yield b"x" * 700
            yield b"y" * 300

        return StreamingResponse(chunks())

    @app.get("/api/hang")
    async def hang(user=Depends(get_current_user)):
        app.state.entered += 1
        await asyncio.sleep(30)

    return app


def client_for(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers={"Authorization": "Bearer t"},
    )


def usage_rows(engine, tenant_id, metric):
    with Session(engine) as session:
        rows = session.exec(
            select(UsageAdmission).where(
                UsageAdmission.tenant_id == tenant_id, UsageAdmission.metric == metric
            )
        ).all()
        return [(row.reserved, row.actual, row.status) for row in rows]


def window_used(engine, tenant_id, metric, period="monthly"):
    from backend.modules.metering.balances import balance_state, windows

    with Session(engine) as session:
        since = datetime.fromisoformat(windows(datetime.now(timezone.utc))[period])
        state = balance_state(session, tenant_id, metric, "lodge", since=since)
        return state.windows[period]["used"] + state.unfolded, state.pending, state.active


async def in_flight(url: str, tenant_id: uuid.UUID) -> int:
    import redis.asyncio as aioredis

    client = aioredis.from_url(url)
    try:
        return await client.zcard(f"lodge:admit:req:{tenant_id}")
    finally:
        await client.aclose()


async def test_steady_state_admission_issues_no_database_statements(
    engine, committed, redis_server, monkeypatch
):
    tenant_id = committed(
        {
            "max_concurrent_requests": 400,
            "allowances": [{"metric": "api_calls", "limit": 2_000_000, "period": "monthly"}],
        }
    )
    monkeypatch.setattr(request_admission, "FLUSH_INTERVAL_S", 3600.0)
    monkeypatch.setattr(request_admission, "POLICY_TTL_S", 3600.0)
    monkeypatch.setattr(request_usage, "SNAPSHOT_REFRESH_S", 3600.0)
    statements: list[str] = []

    async with client_for(build_app(tenant_id)) as client:
        assert (await client.get("/api/read")).status_code == 200  # loads policy, snapshot

        def record(conn, cursor, statement, *rest):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        try:
            results = await asyncio.gather(*[client.get("/api/read") for _ in range(100)])
        finally:
            event.remove(engine, "before_cursor_execute", record)
    assert all(r.status_code == 200 for r in results)
    # Sign-in reads the person's organizations once per request; admission adds nothing.
    admission_statements = [s for s in statements if "tenant_memberships" not in s]
    assert admission_statements == [], admission_statements[:3]
    assert len(statements) == 100


async def test_ceiling_refuses_the_overflow_with_retry_after_and_never_locks(
    engine, committed, redis_server
):
    tenant_id = committed({"max_concurrent_requests": 5})
    app = build_app(tenant_id, handler_delay=0.4)

    async with client_for(app) as client:
        results = await asyncio.gather(*[client.get("/api/read") for _ in range(30)])

    refused = [r for r in results if r.status_code == 429]
    assert sorted(r.status_code for r in results).count(200) == 5
    assert len(refused) == 25
    assert all(r.headers["retry-after"] == "1" for r in refused)
    assert all(r.json()["detail"]["code"] == "concurrency_exhausted" for r in refused)
    assert app.state.entered == 5
    assert await in_flight(redis_server, tenant_id) == 0


async def test_slot_is_released_after_success_error_and_client_disconnect(committed, redis_server):
    tenant_id = committed({"max_concurrent_requests": 3})
    app = build_app(tenant_id)

    async with client_for(app) as client:
        assert (await client.get("/api/read")).status_code == 200
        assert (await client.get("/api/boom")).status_code == 500
        assert (await client.get("/api/stream")).status_code == 200
        hung = [asyncio.create_task(client.get("/api/hang")) for _ in range(3)]
        for _ in range(100):
            if app.state.entered >= 3:
                break
            await asyncio.sleep(0.02)
        assert await in_flight(redis_server, tenant_id) == 3
        assert (await client.get("/api/read")).status_code == 429
        for task in hung:
            task.cancel()
        await asyncio.gather(*hung, return_exceptions=True)
        for _ in range(100):
            if await in_flight(redis_server, tenant_id) == 0:
                break
            await asyncio.sleep(0.02)
        assert await in_flight(redis_server, tenant_id) == 0
        assert (await client.get("/api/read")).status_code == 200


async def test_redis_outage_keeps_serving_with_a_per_process_ceiling(committed):
    tenant_id = committed({"max_concurrent_requests": 2})
    app = build_app(tenant_id, handler_delay=0.3)

    async with client_for(app) as client:
        started = time.monotonic()
        results = await asyncio.gather(*[client.get("/api/read") for _ in range(6)])
        elapsed = time.monotonic() - started

    codes = sorted(r.status_code for r in results)
    assert codes == [200, 200, 429, 429, 429, 429]
    assert elapsed < 2.0
    assert not admission.leases.available


async def test_totals_are_exact_and_recorded_in_aggregate(engine, committed, redis_server):
    tenant_id = committed(
        {
            "max_concurrent_requests": 400,
            "allowances": [
                {"metric": "api_calls", "limit": 2_000_000},
                {"metric": "egress_bytes", "limit": 10**12},
            ],
        }
    )
    async with client_for(build_app(tenant_id)) as client:
        results = await asyncio.gather(*[client.get("/api/stream") for _ in range(57)])
        await admission.flush()
    assert all(r.status_code == 200 for r in results)

    calls = usage_rows(engine, tenant_id, "api_calls")
    assert len(calls) <= 2, "one row per process, scope, metric and minute, not one per request"
    assert sum(actual for _reserved, actual, _status in calls) == 57
    assert (
        sum(actual for _reserved, actual, _status in usage_rows(engine, tenant_id, "egress_bytes"))
        == 57 * 1000
    )
    assert window_used(engine, tenant_id, "api_calls") == (57, 0, 0)
    assert window_used(engine, tenant_id, "egress_bytes")[0] == 57 * 1000
    with Session(engine) as session:
        assert committed_usage(session, tenant_id=tenant_id, metric="api_calls", since=EPOCH) == (
            57,
            0,
        )
        assert _settled(session, tenant_id, "api_calls", EPOCH, FAR) == 57
        assert _settled(session, tenant_id, "egress_bytes", EPOCH, FAR) == 57 * 1000


async def test_flush_failure_loses_nothing_and_a_replayed_flush_adds_nothing(
    engine, committed, redis_server, monkeypatch
):
    tenant_id = committed({"allowances": [{"metric": "api_calls", "limit": 2_000_000}]})
    async with client_for(build_app(tenant_id)) as client:
        for _ in range(10):
            await client.get("/api/read")
        real = request_admission.write_buckets
        calls = {"n": 0}

        def flaky(session, process_id, taken):
            calls["n"] += 1
            real(session, process_id, taken)
            if calls["n"] == 1:
                raise RuntimeError("connection lost before the commit was acknowledged")

        monkeypatch.setattr(request_admission, "write_buckets", flaky)
        with pytest.raises(RuntimeError):
            await admission.flush()
        for _ in range(5):
            await client.get("/api/read")
        await admission.flush()

    assert window_used(engine, tenant_id, "api_calls")[0] == 15
    assert sum(a for _r, a, _s in usage_rows(engine, tenant_id, "api_calls")) == 15


def test_replaying_a_committed_bucket_write_does_not_double_count(engine, committed):
    from backend.modules.metering.request_usage import write_buckets

    tenant_id = committed({"allowances": [{"metric": "api_calls", "limit": 2_000_000}]})
    process = uuid.uuid4()
    minute = datetime.now(timezone.utc).replace(second=0, microsecond=0)

    for total in (40, 40, 55):
        with Session(engine) as session:
            write_buckets(session, process, [((tenant_id, "api_calls", minute), total, 0)])
            session.commit()

    assert window_used(engine, tenant_id, "api_calls")[0] == 55
    assert [actual for _r, actual, _s in usage_rows(engine, tenant_id, "api_calls")] == [55]


async def test_allowance_is_exact_inside_its_margin_under_concurrency(
    engine, committed, redis_server, monkeypatch
):
    monkeypatch.setattr(request_usage, "REQUEST_MARGIN", 30)
    tenant_id = committed({"allowances": [{"metric": "api_calls", "limit": 100}]})

    async with client_for(build_app(tenant_id)) as client:
        results = await asyncio.gather(*[client.get("/api/read") for _ in range(160)])
        await admission.flush()

    codes = [r.status_code for r in results]
    assert codes.count(200) == 100 and codes.count(429) == 60
    assert all("retry-after" not in r.headers for r in results if r.status_code == 429)
    with Session(engine) as session:
        assert committed_usage(session, tenant_id=tenant_id, metric="api_calls", since=EPOCH) == (
            100,
            0,
        )


async def test_billed_allowance_admits_past_its_limit(engine, committed, redis_server):
    tenant_id = committed(
        {"allowances": [{"metric": "api_calls", "limit": 3, "overage_usd_per_unit": 1.0}]}
    )
    async with client_for(build_app(tenant_id)) as client:
        results = await asyncio.gather(*[client.get("/api/read") for _ in range(12)])
        await admission.flush()

    assert [r.status_code for r in results] == [200] * 12
    assert window_used(engine, tenant_id, "api_calls")[0] == 12


@pytest.mark.parametrize("status", ["suspended", "deleted"])
async def test_inactive_tenant_is_refused(committed, redis_server, status):
    tenant_id = committed({"max_concurrent_requests": 5}, status=status)
    async with client_for(build_app(tenant_id, api_key=True)) as client:
        refused = await client.get("/api/read")

    assert refused.status_code == 429
    assert refused.json()["detail"]["code"] == "tenant_unavailable"


async def test_suspension_applies_within_the_policy_refresh_interval(
    engine, committed, redis_server, monkeypatch
):
    monkeypatch.setattr(request_admission, "POLICY_TTL_S", 0.2)
    tenant_id = committed({"max_concurrent_requests": 5})
    async with client_for(build_app(tenant_id, api_key=True)) as client:
        assert (await client.get("/api/read")).status_code == 200
        with Session(engine) as session:
            session.get(Tenant, tenant_id).status = "suspended"
            session.commit()
        await asyncio.sleep(0.3)
        assert (await client.get("/api/read")).status_code == 429


async def test_policy_outage_serves_the_cached_policy_then_refuses_as_busy(
    committed, redis_server, monkeypatch
):
    from sqlalchemy.exc import OperationalError

    monkeypatch.setattr(request_admission, "POLICY_TTL_S", 0.05)
    tenant_id = committed({"max_concurrent_requests": 5})
    async with client_for(build_app(tenant_id)) as client:
        assert (await client.get("/api/read")).status_code == 200

        def unavailable():
            raise OperationalError("SELECT", {}, Exception("database down"))

        monkeypatch.setattr(resource_metering, "get_control_session", unavailable)
        await asyncio.sleep(0.1)
        assert (await client.get("/api/read")).status_code == 200
        monkeypatch.setattr(request_admission, "POLICY_STALE_OK_S", 0.0)
        busy = await client.get("/api/read")

    assert busy.status_code == 503
    assert busy.headers["retry-after"] == "1"


def test_replicas_stay_within_the_overshoot_bound(engine, committed, monkeypatch):
    """Replicas that cannot see each other between refreshes never pass limit + one cycle.

    Each cycle every replica admits ``per_replica`` requests from its own
    snapshot, then all flush and refresh. With ``cycle_total <= margin`` the
    limit holds exactly; the assertion below is the documented worst case.
    """
    limit, margin, replicas, per_replica = 1000, 120, 3, 30
    monkeypatch.setattr(request_usage, "REQUEST_MARGIN", margin)
    monkeypatch.setattr(request_admission, "POLICY_TTL_S", 3600.0)
    tenant_id = committed({"allowances": [{"metric": "api_calls", "limit": limit}]})

    def reserve_exact():
        from backend.modules.metering.resources import admit_resources

        with Session(engine) as session:
            rows = admit_resources(
                session,
                tenant_id=tenant_id,
                project_id=None,
                quantities={"api_calls": 1, "egress_bytes": 0},
                operation_id=uuid.uuid4(),
                kind="request",
                check_concurrency=False,
            )
            ids = [(r.id, r.metric, r.tenant_id) for r in rows]
            session.commit()
            return ids

    from backend.modules.metering.admission import settle
    from backend.modules.metering.request_admission import RequestAdmission

    # Flushes and refreshes happen only where the test says, between cycles.
    monkeypatch.setattr(RequestAdmission, "_ensure_maintenance", lambda self: None)
    nodes = [RequestAdmission() for _ in range(replicas)]

    async def cycle() -> int:
        count = 0
        for node in nodes:
            for _ in range(per_replica):
                try:
                    got = await node.admit(
                        tenant_id,
                        enforce=True,
                        factory=lambda: Session(engine),
                        reserve_exact=reserve_exact,
                    )
                except Exception:
                    continue
                count += 1
                for row in got.reservations:
                    with Session(engine) as session:
                        settle(session, admission_id=row[0], tenant_id=tenant_id, actual=1)
                        session.commit()
        for node in nodes:
            await node.flush()
        for node in nodes:
            node.guard.reload(lambda: Session(engine), list(node.guard._snapshots.items()))
        return count

    async def run() -> int:
        total = 0
        for _ in range(60):
            total += await cycle()
        return total

    admitted_total = asyncio.run(run())

    cycle_total = replicas * per_replica
    assert cycle_total <= margin
    assert admitted_total == limit, "within the margin the limit is exact"
    with Session(engine) as session:
        used, pending = committed_usage(
            session, tenant_id=tenant_id, metric="api_calls", since=EPOCH
        )
    assert used + pending == limit
