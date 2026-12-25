"""Measure what request admission costs one request: statements and wall time.

    TEST_DATABASE_URL=postgresql+psycopg2://user@127.0.0.1:PORT/migrated_db \\
      uv run ... python -m scripts.loadtest.bench_admission \\
        --redis-url redis://127.0.0.1:6379/0 --concurrency 1,25,100 --requests 600

Runs the real ``ResourceMeteringMiddleware`` and ``get_current_user`` around a
handler that does nothing, for a tenant that carries the production policy
shape (an in-flight ceiling and a monthly ``api_calls`` allowance), against a
LOCAL database with a control pool sized like production (5 + 5). The handler
does no work, so the numbers are admission plus the framework floor; compare
two checkouts, or read the difference against ``--baseline`` (no policy).

``--rtt-ms`` adds that many milliseconds to every statement, standing in for
the network round trip to a managed database (production is 1-2 ms), which a
loopback socket does not have.

Never point this at a shared or production database: it creates and deletes
one tenant and its usage rows.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import time
import uuid
from types import SimpleNamespace


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


async def run(args: argparse.Namespace) -> None:
    import httpx
    from fastapi import Depends, FastAPI
    from sqlalchemy import create_engine, delete, event
    from sqlmodel import Session

    from backend.api.auth.dependencies import get_auth_provider, get_current_user
    from backend.config import settings
    from backend.core.auth.base import AuthUser
    from backend.core.middleware import resource_metering
    from backend.core.middleware.tenant_context import TenantContextMiddleware
    from backend.models.tenants.tenants import Tenant
    from backend.models.usage.admissions import UsageAdmission, UsageBalance

    url = os.environ["TEST_DATABASE_URL"]
    if "127.0.0.1" not in url and "localhost" not in url:
        raise SystemExit("Refusing to benchmark against a non-local database")
    settings.redis_url = args.redis_url
    engine = create_engine(url, pool_size=5, max_overflow=5, pool_timeout=10)
    statements = [0]

    @event.listens_for(engine, "before_cursor_execute")
    def count(*_args) -> None:
        statements[0] += 1
        if args.rtt_ms:
            time.sleep(args.rtt_ms / 1000)

    resource_metering.get_control_session = lambda: Session(engine)
    policy = (
        {}
        if args.baseline
        else {
            "max_concurrent_requests": 400,
            "allowances": [{"metric": "api_calls", "limit": 2_000_000, "period": "monthly"}],
        }
    )
    with Session(engine) as session:
        tenant = Tenant(
            name="admission bench",
            slug=f"bench-{uuid.uuid4().hex[:8]}",
            settings_json={"resources": policy},
        )
        session.add(tenant)
        session.commit()
        tenant_id = tenant.id

    async def authenticate(_token):
        return AuthUser(
            user_id=str(uuid.uuid4()), email="b@example.com", display_name="B", tenant_id=tenant_id
        )

    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    app.dependency_overrides[get_auth_provider] = lambda: SimpleNamespace(
        validate_access_token=authenticate
    )

    @app.get("/api/noop")
    async def noop(user=Depends(get_current_user)):
        return {"ok": True}

    transport = httpx.ASGITransport(app=app)
    print(
        f"{'concurrency':>11} {'req':>6} {'p50 ms':>8} {'p95 ms':>8} {'req/s':>8} "
        f"{'stmts/req':>10} {'errors':>7}"
    )
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://bench", headers={"Authorization": "Bearer b"}
        ) as client:
            for _ in range(20):
                await client.get("/api/noop")
            for concurrency in args.concurrency:
                latencies: list[float] = []
                errors = 0
                before = statements[0]
                gate = asyncio.Semaphore(concurrency)

                async def one() -> None:
                    nonlocal errors
                    async with gate:
                        started = time.perf_counter()
                        response = await client.get("/api/noop")
                        latencies.append((time.perf_counter() - started) * 1000)
                        errors += response.status_code != 200

                wall = time.perf_counter()
                await asyncio.gather(*[one() for _ in range(args.requests)])
                wall = time.perf_counter() - wall
                print(
                    f"{concurrency:>11} {args.requests:>6} {statistics.median(latencies):>8.2f} "
                    f"{percentile(latencies, 0.95):>8.2f} {args.requests / wall:>8.0f} "
                    f"{(statements[0] - before) / args.requests:>10.2f} {errors:>7}"
                )
            try:
                from backend.modules.metering.request_admission import admission

                await admission.shutdown()
            except ImportError:
                pass
    finally:
        with Session(engine) as session:
            session.execute(delete(UsageAdmission).where(UsageAdmission.tenant_id == tenant_id))
            session.execute(delete(UsageBalance).where(UsageBalance.scope == str(tenant_id)))
            session.execute(delete(Tenant).where(Tenant.id == tenant_id))
            session.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--redis-url", default="redis://127.0.0.1:6379/0")
    parser.add_argument(
        "--concurrency", default="1,25,100", type=lambda v: [int(x) for x in v.split(",")]
    )
    parser.add_argument("--requests", type=int, default=600)
    parser.add_argument("--rtt-ms", type=float, default=0.0)
    parser.add_argument("--baseline", action="store_true", help="tenant without a policy")
    asyncio.run(run(parser.parse_args(argv)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
