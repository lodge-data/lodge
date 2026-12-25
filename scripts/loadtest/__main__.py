"""Command line entry: ``python -m scripts.loadtest --scenario FILE --base-url URL``."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import replace
from ipaddress import ip_address
from pathlib import Path

import httpx

from .engine import StepResult, require_same_origin, run_step
from .report import build_report, render_markdown, render_text
from .scenario import Auth, Scenario, ScenarioError, SessionItem, load_scenario

DEFAULT_STEPS = "1,5,10,25,50"


def require_local_origin(url: str) -> None:
    """Prevent load runs from accidentally targeting shared environments."""
    try:
        target = httpx.URL(url)
        host = target.host
        loopback = host == "localhost" or bool(host and ip_address(host).is_loopback)
    except (httpx.InvalidURL, ValueError) as exc:
        raise ScenarioError("load tests require a local loopback URL") from exc
    if target.scheme not in {"http", "https"} or not loopback or target.username or target.password:
        raise ScenarioError("load tests require a local loopback URL")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m scripts.loadtest", description=__doc__)
    parser.add_argument("--scenario", required=True, type=Path)
    parser.add_argument("--base-url", help="API origin, e.g. http://127.0.0.1:8000")
    parser.add_argument(
        "--steps", default=DEFAULT_STEPS, help="comma-separated virtual user counts, one run each"
    )
    parser.add_argument("--step-duration", type=float, default=30.0, help="seconds per step")
    parser.add_argument("--warmup", type=float, default=0.0, help="seconds of untimed load first")
    parser.add_argument(
        "--max-parallel",
        type=int,
        default=8,
        help="concurrent requests one user may have in flight (host bridge: 8)",
    )
    parser.add_argument(
        "--think-scale",
        type=float,
        default=1.0,
        help="multiplier on the scenario's think time; 0 removes pauses to find the ceiling",
    )
    parser.add_argument("--timeout", type=float, default=60.0, help="per-request seconds")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--insecure", action="store_true", help="skip TLS verification")
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--markdown-out", type=Path)
    parser.add_argument(
        "--only-flow",
        help="replay just this flow in a loop instead of the scenario's session",
    )
    parser.add_argument("--validate", action="store_true", help="parse the scenario and exit")
    return parser.parse_args(argv)


async def authenticate(
    auth: Auth, client: httpx.AsyncClient, environ: dict[str, str]
) -> list[dict[str, str]]:
    """Request headers for each identity the users will rotate through."""
    if auth.mode == "none":
        return [{}]
    if auth.mode == "auto":
        auth = replace(auth, mode="bearer" if environ.get(auth.token_env or "") else "login")
    if auth.mode == "bearer":
        raw = environ.get(auth.token_env or "")
        if not raw:
            raise ScenarioError(f"set {auth.token_env} to one or more comma-separated tokens")
        return [{"Authorization": f"Bearer {token.strip()}"} for token in raw.split(",")]
    email = environ.get(auth.email_env or "")
    password = environ.get(auth.password_env or "")
    if not email or not password:
        raise ScenarioError(f"set {auth.email_env} and {auth.password_env}")
    require_same_origin(client, auth.login_path or "")
    response = await client.post(auth.login_path or "", json={"email": email, "password": password})
    if response.status_code != 200:
        raise ScenarioError(f"login failed with HTTP {response.status_code}")
    return [{}]


async def run(args: argparse.Namespace, scenario: Scenario) -> list[StepResult]:
    require_local_origin(args.base_url)
    steps = [int(value) for value in args.steps.split(",")]
    if any(count < 1 for count in steps):
        raise ScenarioError("--steps counts must be at least 1")
    widest = max(steps) * args.max_parallel + 8
    limits = httpx.Limits(max_connections=widest, max_keepalive_connections=widest)
    async with httpx.AsyncClient(
        base_url=args.base_url,
        timeout=args.timeout,
        verify=not args.insecure,
        trust_env=False,
        limits=limits,
    ) as client:
        identities = await authenticate(scenario.auth, client, dict(os.environ))
        options = {
            "max_parallel": args.max_parallel,
            "think_scale": args.think_scale,
            "seed": args.seed,
        }
        if args.warmup > 0:
            await run_step(
                scenario, client, identities, vus=min(steps), duration_s=args.warmup, **options
            )
        results = []
        for count in steps:
            print(f"step: {count} virtual users for {args.step_duration:.0f}s", file=sys.stderr)
            results.append(
                await run_step(
                    scenario,
                    client,
                    identities,
                    vus=count,
                    duration_s=args.step_duration,
                    **options,
                )
            )
        return results


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        scenario = load_scenario(args.scenario)
    except ScenarioError as exc:
        print(f"scenario error: {exc}", file=sys.stderr)
        return 2
    if args.only_flow:
        if args.only_flow not in scenario.flows:
            print(f"scenario error: no flow named {args.only_flow!r}", file=sys.stderr)
            return 2
        scenario = replace(
            scenario, session=(SessionItem(flow=args.only_flow, choose=(), times=(1, 1)),)
        )
    if args.validate:
        print(f"scenario '{scenario.name}' is valid: {len(scenario.flows)} flows")
        return 0
    if not args.base_url:
        print("--base-url is required to run", file=sys.stderr)
        return 2
    try:
        results = asyncio.run(run(args, scenario))
    except ScenarioError as exc:
        print(f"scenario error: {exc}", file=sys.stderr)
        return 2
    report = build_report(
        scenario.name,
        args.base_url,
        {
            "step_duration_s": args.step_duration,
            "max_parallel": args.max_parallel,
            "think_scale": args.think_scale,
            "seed": args.seed,
        },
        results,
    )
    print(render_text(report))
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2))
    if args.markdown_out:
        args.markdown_out.write_text(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
