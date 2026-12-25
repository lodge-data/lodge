"""Measure what a cached entity read costs: statements and wall time per hit.

    ./scripts/dev-local-env.sh -- uv run ... python -m scripts.loadtest.bench_cached_reads \\
        --project-id <uuid> --rtt-ms 1.5

Drives the real application (``backend.main``, its middleware and lifespan)
in-process against a LOCAL database seeded by ``scripts.loadtest.seed`` and
warmed by ``scripts.loadtest.warm``, and measures four reads once their
response is stored: a cohort summary, an entity page, a relationship
traversal, and a cohort revalidation answered 304. Each is requested until it
is a hit, then ``--repeat`` more times one at a time; the table reports the
statements per hit on the data and control pools and the median wall time.

``--rtt-ms`` adds that many milliseconds to every statement, standing in for
the round trip to a managed database (production is 1-2 ms), which a loopback
socket does not have. ``--show-sql`` prints every statement of one hit of each
read, so a regression names the statement it added.

Never point this at a shared or production database.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import time
from collections.abc import Callable
from typing import Any

from .seed import local_only
from .stats import percentile

COHORT_BODY: dict[str, Any] = {
    "entity_ids": [],
    "cohort": {
        "entity_type": "basketball_team",
        "prop": [],
        "group_filters": {"sp_team_gender": ["MALE"]},
        "fields": [],
        "view": "summary",
        "limit": 10000,
        "cursor": None,
    },
    "as_of": "2027-07-31T23:59:59.999Z",
    "include_snapshot": False,
    "property_names": ["sp_team_season", "sp_team_gender"],
    "history_summary": {
        "start": "2018-08-01T00:00:00Z",
        "end": "2027-07-31T23:59:59.999Z",
        "anchor_property": "sp_team_season",
        "group_by": ["sp_team_season", "sp_team_gender"],
        "timestamp_mode": "none",
        "include_source_refs": False,
        "wire_format": "compact",
        "value_fields": ["count"],
        "windows": [
            {
                "key": f"{year}-{str(year + 1)[2:]}",
                "start": f"{year}-08-01T00:00:00Z",
                "end": f"{year + 1}-07-31T23:59:59.999Z",
            }
            for year in range(2018, 2027)
        ],
        "projection": {
            "measures": [
                "entity_count",
                "window_entity_count",
                "group_count",
                "observation_count",
                "group_change_count",
            ]
        },
    },
}


async def run(args: argparse.Namespace) -> None:
    import httpx
    from sqlalchemy import event, select
    from sqlmodel import Session, col

    import backend.main as main_module
    from backend.app_database import control_engine, engine, sync_database_url
    from backend.models.knowledge.entities import Entity

    local_only(sync_database_url)
    counts = {"data": 0, "control": 0, "stamps": 0, "transactions": 0}
    captured: list[str] | None = None

    def counter(name: str) -> Callable[..., None]:
        def on_execute(_conn, _cursor, statement, *_rest) -> None:
            counts[name] += 1
            if captured is not None:
                captured.append(f"[{name}] " + " ".join(str(statement).split())[:240])
            if args.rtt_ms:
                time.sleep(args.rtt_ms / 1000)

        return on_execute

    event.listen(engine, "before_cursor_execute", counter("data"))
    event.listen(control_engine, "before_cursor_execute", counter("control"))

    # Round trips SQLAlchemy does not report as statements: the access-setting
    # stamp written straight to the driver, and BEGIN plus COMMIT or ROLLBACK
    # around every transaction (psycopg2 sends BEGIN as its own command).
    from backend.core.db import access_settings

    original_write = access_settings._write

    def counted_write(*write_args, **write_kwargs) -> None:
        counts["stamps"] += 1
        if args.rtt_ms:
            time.sleep(args.rtt_ms / 1000)
        if captured is not None:
            captured.append("[stamp] set_config(lodge.tenant_id, principal_kind, principal_id)")
        original_write(*write_args, **write_kwargs)

    access_settings._write = counted_write

    def on_begin(conn) -> None:
        counts["transactions"] += 1
        if captured is not None:
            pool = "control" if conn.engine is control_engine else "data"
            captured.append(f"[{pool}] BEGIN (and COMMIT or ROLLBACK)")
        if args.rtt_ms:
            # BEGIN now and COMMIT or ROLLBACK later: two round trips.
            time.sleep(2 * args.rtt_ms / 1000)

    for pool_engine in (engine, control_engine):
        event.listen(pool_engine, "begin", on_begin)

    with Session(engine) as session:
        start_id = session.execute(
            select(col(Entity.id)).where(
                col(Entity.project_id) == args.project_id,
                col(Entity.entity_type) == "basketball_team",
            )
        ).scalar()
    if start_id is None:
        raise SystemExit("The project has no seeded basketball_team entity; run the seed first.")

    query = {"project_id": args.project_id}
    reads: dict[str, dict[str, Any]] = {
        "cohort summary": {
            "method": "POST",
            "url": "/api/ontology/entities/timeseries-snapshot/batch",
            "json": COHORT_BODY,
        },
        "entity page": {
            "method": "GET",
            "url": "/api/ontology/entities/page",
            "params": {
                "entity_type": "basketball_team",
                "prop": "gender:in:MALE,men",
                "limit": "50",
                "relationship_limit": "0",
                "fields": ["team_name", "market", "gender", "team_key"],
            },
        },
        "relationship traversal": {
            "method": "POST",
            "url": "/api/ontology/relationships/traverse",
            "json": {"start_entity_ids": [str(start_id)], "relationship_types": ["plays_for"]},
        },
    }

    app = main_module.app
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://api.test",
            headers={"Accept-Encoding": "gzip", "X-Tenant-Id": args.tenant_id},
        ) as client:
            login = await client.post(
                "/api/auth/login", json={"email": args.email, "password": args.password}
            )
            login.raise_for_status()

            async def send(spec: dict[str, Any], headers: dict[str, str] | None = None):
                params = {**query, **spec.get("params", {})}
                return await client.request(
                    spec["method"],
                    spec["url"],
                    params=params,
                    json=spec.get("json"),
                    headers=headers or {},
                )

            async def until_hit(name: str, spec: dict[str, Any]) -> str:
                for _ in range(40):
                    response = await send(spec)
                    if response.status_code == 503:
                        await asyncio.sleep(0.5)
                        continue
                    if response.status_code != 200:
                        raise SystemExit(f"{name}: {response.status_code} {response.text[:500]}")
                    if response.headers.get("content-encoding") == "gzip" and response.headers.get(
                        "etag"
                    ):
                        return response.headers["etag"]
                    await asyncio.sleep(0.2)
                raise SystemExit(f"{name}: never became a cache hit (is the read cache enabled?)")

            etags = {name: await until_hit(name, spec) for name, spec in reads.items()}
            cases: dict[str, tuple[dict[str, Any], dict[str, str], int]] = {
                name: (spec, {}, 200) for name, spec in reads.items()
            }
            cases["cohort revalidation (304)"] = (
                reads["cohort summary"],
                {"If-None-Match": etags["cohort summary"]},
                304,
            )

            print(
                f"{'read':<28} {'hits':>5} {'data stmts':>11} {'control stmts':>14} "
                f"{'stamps':>7} {'txns':>5} {'round trips':>12} {'p50 ms':>8} {'p95 ms':>8}"
            )
            for name, (spec, headers, status) in cases.items():
                for _ in range(3):
                    await send(spec, headers)
                latencies: list[float] = []
                before = dict(counts)
                for _ in range(args.repeat):
                    started = time.perf_counter()
                    response = await send(spec, headers)
                    latencies.append((time.perf_counter() - started) * 1000)
                    if response.status_code != status:
                        raise SystemExit(f"{name}: expected {status}, got {response.status_code}")
                # Usage the middleware buffered is written by its flush loop.
                await asyncio.sleep(args.settle_seconds)
                ordered = sorted(latencies)
                per = {key: (counts[key] - before[key]) / args.repeat for key in counts}
                trips = per["data"] + per["control"] + per["stamps"] + 2 * per["transactions"]
                print(
                    f"{name:<28} {args.repeat:>5} {per['data']:>11.2f} {per['control']:>14.2f} "
                    f"{per['stamps']:>7.2f} {per['transactions']:>5.2f} {trips:>12.2f} "
                    f"{percentile(ordered, 0.5):>8.2f} {percentile(ordered, 0.95):>8.2f}"
                )
            if args.show_sql:
                for name, (spec, headers, _status) in cases.items():
                    captured = []
                    await send(spec, headers)
                    await asyncio.sleep(args.settle_seconds)
                    lines, captured = captured, None
                    print(f"\n{name}: {len(lines)} statements")
                    for line in lines:
                        print("  " + line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument(
        "--tenant-id",
        default=os.environ.get("LODGE_LOADTEST_TENANT_ID", "00000000-0000-4000-8000-000000000001"),
    )
    parser.add_argument(
        "--email", default=os.environ.get("LODGE_LOADTEST_EMAIL", "analyst@lodge.local")
    )
    parser.add_argument("--password", default=os.environ.get("LODGE_LOADTEST_PASSWORD", "password"))
    parser.add_argument("--repeat", type=int, default=30)
    parser.add_argument("--rtt-ms", type=float, default=0.0)
    parser.add_argument(
        "--settle-seconds",
        type=float,
        default=1.5,
        help="wait after each batch so buffered usage is flushed and counted",
    )
    parser.add_argument("--show-sql", action="store_true")
    asyncio.run(run(parser.parse_args(argv)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
