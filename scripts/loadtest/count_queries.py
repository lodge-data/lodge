"""Count the database round trips each request of a scenario costs, per connection pool.

    ./scripts/dev-local-env.sh -- uv run ... python -m scripts.loadtest.count_queries \\
        --scenario scripts/loadtest/scenarios/sports_analytics_360.yaml

Wall-clock throughput on a shared development machine moves with whatever else
it is running. Statements per request do not: multiplied by the round-trip time
to the production database they give the latency a request spends on the wire,
and divided into a pool's size they give the most requests per second the pool
can sustain. Runs in-process against a LOCAL database, one request at a time.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
from collections import defaultdict
from pathlib import Path

import httpx

from .engine import StepResult, VirtualUser
from .scenario import load_scenario
from .seed import local_only


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True, type=Path)
    parser.add_argument("--repeat", type=int, default=3, help="runs per flow; the first is cold")
    args = parser.parse_args(argv)

    from sqlalchemy import event

    import backend.main as main_module
    from backend.app_database import control_engine, engine, sync_database_url

    local_only(sync_database_url)
    scenario = load_scenario(args.scenario)
    counts = {"data": 0, "control": 0}
    per_endpoint: dict[str, list[tuple[int, int]]] = defaultdict(list)

    def counter(name: str):
        def on_execute(*_args) -> None:
            counts[name] += 1

        return on_execute

    event.listen(engine, "before_cursor_execute", counter("data"))
    event.listen(control_engine, "before_cursor_execute", counter("control"))

    original_send = VirtualUser._send

    async def counted_send(self, spec, *rest):
        before = dict(counts)
        outcome = await original_send(self, spec, *rest)
        per_endpoint[spec.name].append(
            (counts["data"] - before["data"], counts["control"] - before["control"])
        )
        return outcome

    VirtualUser._send = counted_send  # type: ignore[method-assign]

    async def measure() -> None:
        app = main_module.app
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
                login = await client.post(
                    scenario.auth.login_path or "",
                    json={
                        "email": os.environ[scenario.auth.email_env or ""],
                        "password": os.environ[scenario.auth.password_env or ""],
                    },
                )
                login.raise_for_status()
                for flow in scenario.flows.values():
                    for _ in range(args.repeat):
                        user = VirtualUser(
                            scenario,
                            client,
                            {},
                            random.Random(1),
                            max_parallel=1,
                            think_scale=0,
                            result=StepResult(vus=1),
                        )
                        await user.run_flow(flow)

    asyncio.run(measure())
    print(
        f"{'endpoint':<26} {'requests':>8} {'data stmts':>11} {'control stmts':>14}  (warm)"
    )
    for name, samples in per_endpoint.items():
        warm = samples[len(samples) // args.repeat :] or samples
        data = round(sum(d for d, _ in warm) / len(warm))
        control = round(sum(c for _, c in warm) / len(warm))
        print(f"{name:<26} {len(warm):>8} {data:>11} {control:>14}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
