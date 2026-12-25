"""Realtime collaboration load test.

Spawns N concurrent Yjs WebSocket clients against one document
workspace. Half are silent observers, half are typers — each typer
emits a small edit every ~5 seconds with a wall-clock timestamp
stamped into the edit. Observers read the timestamp on receipt and
report propagation latency.

Pass criterion:
    p95 propagation latency < 500 ms with 50 concurrent clients,
    error rate < 1%.

Usage:
    python -m scripts.load.realtime_load --clients 50 --duration 300

The default values match the suite's minimum SLO. Bump --clients
to find the saturation point; the verdict flips to "fail" when
the threshold is breached.

Pre-requisites:
    1. The realtime sidecar is running (default ws://localhost:1235).
    2. ``LODGE_AUTH_COOKIE_FILE`` points at a cookies file produced
       by a successful login as the seeded admin user.
    3. ``LODGE_API_URL`` overrides the default http://localhost:8068
       only if the API sidecar runs on a non-standard port.

The script does not depend on the Yjs Python binding — it uses raw
binary frames, which is enough to measure round-trip latency. A
production-shape test that exercises CRDT merge logic should swap
in a real Yjs client; this script only measures transport latency.
"""

from __future__ import annotations

import argparse
import asyncio
import http.cookiejar
import json
import os
import random
import statistics
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
import websockets

DEFAULT_API_URL = "http://localhost:8068"
DEFAULT_WS_URL = "ws://localhost:1235"
DEFAULT_TYPER_INTERVAL_S = 5.0
PRIMARY_P95_LATENCY_MS = 500
PRIMARY_ERROR_RATE_THRESHOLD = 0.01


@dataclass
class RunResult:
    area: str = "realtime"
    duration_s: float = 0.0
    clients: int = 0
    typers: int = 0
    observers: int = 0
    propagations_observed: int = 0
    p50_ms: float = 0.0
    p95_ms: float = 0.0
    p99_ms: float = 0.0
    errors: int = 0
    error_rate: float = 0.0
    verdict: str = "pass"
    threshold_p95_ms: int = PRIMARY_P95_LATENCY_MS
    threshold_error_rate: float = PRIMARY_ERROR_RATE_THRESHOLD
    failures: list[str] = field(default_factory=list)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    sorted_values = sorted(values)
    index = max(0, min(len(sorted_values) - 1, int(pct * len(sorted_values))))
    return sorted_values[index]


async def _login_and_load_cookies(
    api_url: str, cookie_file: str
) -> http.cookiejar.MozillaCookieJar:
    """Load a Mozilla-format cookie jar produced by a prior
    ``curl -c cookies.txt`` login. The script does not log in
    itself — the runbook spells out the one-time login step so the
    test focuses on realtime, not auth."""
    jar = http.cookiejar.MozillaCookieJar(cookie_file)
    if not os.path.exists(cookie_file):
        raise SystemExit(
            f"cookie file not found: {cookie_file}\n"
            "Create a Mozilla-format cookie jar with a successful login first."
        )
    jar.load(ignore_discard=True, ignore_expires=True)
    return jar


async def _mint_realtime_token(
    api_url: str, asset_id: str, cookies: http.cookiejar.MozillaCookieJar
) -> str:
    async with httpx.AsyncClient(cookies=cookies, base_url=api_url) as client:
        response = await client.post(
            "/api/realtime/session", json={"asset_id": asset_id, "kind": "document"}
        )
        response.raise_for_status()
        body = response.json()
        token = body.get("token")
        if not isinstance(token, str):
            raise SystemExit(f"realtime/session returned no token: {body}")
        return token


async def _typer(
    ws_url: str,
    token: str,
    asset_id: str,
    typer_id: int,
    interval_s: float,
    stop_at: float,
    state: dict[str, Any],
) -> None:
    """Connect a typer client. Emits a small text frame containing
    a stamped wall-clock timestamp every ``interval_s`` seconds.
    Observer clients read the timestamp on arrival to measure
    propagation."""
    url = f"{ws_url}/collaboration?token={token}&doc={asset_id}"
    try:
        async with websockets.connect(url) as ws:
            seq = 0
            while time.time() < stop_at:
                seq += 1
                payload = json.dumps(
                    {
                        "kind": "typer-stamp",
                        "typer_id": typer_id,
                        "seq": seq,
                        "stamp_ms": int(time.time() * 1000),
                    }
                ).encode("utf-8")
                await ws.send(payload)
                await asyncio.sleep(interval_s + random.uniform(-0.5, 0.5))
    except Exception as err:
        state["errors"].append(f"typer {typer_id}: {err}")


async def _observer(
    ws_url: str,
    token: str,
    asset_id: str,
    observer_id: int,
    stop_at: float,
    state: dict[str, Any],
) -> None:
    """Connect an observer client. Records propagation latency for
    every typer-stamp frame received."""
    url = f"{ws_url}/collaboration?token={token}&doc={asset_id}"
    try:
        async with websockets.connect(url) as ws:
            while time.time() < stop_at:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                if isinstance(raw, bytes):
                    try:
                        decoded = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                else:
                    try:
                        decoded = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                if not isinstance(decoded, dict):
                    continue
                if decoded.get("kind") != "typer-stamp":
                    continue
                stamp_ms = decoded.get("stamp_ms")
                if not isinstance(stamp_ms, int):
                    continue
                latency_ms = int(time.time() * 1000) - stamp_ms
                if 0 <= latency_ms <= 60_000:
                    state["latencies_ms"].append(float(latency_ms))
    except Exception as err:
        state["errors"].append(f"observer {observer_id}: {err}")


async def run(
    *,
    api_url: str,
    ws_url: str,
    asset_id: str,
    cookie_file: str,
    clients: int,
    duration_s: float,
    typer_interval_s: float,
) -> RunResult:
    cookies = await _login_and_load_cookies(api_url, cookie_file)
    token = await _mint_realtime_token(api_url, asset_id, cookies)

    typers = clients // 2
    observers = clients - typers

    state: dict[str, Any] = {"latencies_ms": [], "errors": []}
    started_at = time.time()
    stop_at = started_at + duration_s

    tasks: list[asyncio.Task[None]] = []
    for typer_id in range(typers):
        tasks.append(
            asyncio.create_task(
                _typer(
                    ws_url,
                    token,
                    asset_id,
                    typer_id,
                    typer_interval_s,
                    stop_at,
                    state,
                )
            )
        )
    for observer_id in range(observers):
        tasks.append(
            asyncio.create_task(
                _observer(
                    ws_url,
                    token,
                    asset_id,
                    observer_id,
                    stop_at,
                    state,
                )
            )
        )

    await asyncio.gather(*tasks, return_exceptions=True)
    actual_duration = time.time() - started_at

    latencies = state["latencies_ms"]
    errors = len(state["errors"])
    propagations = len(latencies)
    error_rate = errors / max(1, propagations + errors)

    p50 = statistics.median(latencies) if latencies else 0.0
    p95 = _percentile(latencies, 0.95)
    p99 = _percentile(latencies, 0.99)

    failures: list[str] = []
    if p95 > PRIMARY_P95_LATENCY_MS:
        failures.append(f"p95 {p95:.0f}ms > {PRIMARY_P95_LATENCY_MS}ms")
    if error_rate > PRIMARY_ERROR_RATE_THRESHOLD:
        failures.append(
            f"error rate {error_rate:.4f} > {PRIMARY_ERROR_RATE_THRESHOLD}"
        )
    verdict = "fail" if failures else "pass"

    return RunResult(
        duration_s=round(actual_duration, 2),
        clients=clients,
        typers=typers,
        observers=observers,
        propagations_observed=propagations,
        p50_ms=round(p50, 1),
        p95_ms=round(p95, 1),
        p99_ms=round(p99, 1),
        errors=errors,
        error_rate=round(error_rate, 4),
        verdict=verdict,
        failures=failures,
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--clients",
        type=int,
        default=50,
        help="Total concurrent clients (half typers, half observers). Default 50.",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=60.0,
        help="Test duration in seconds. Default 60.",
    )
    parser.add_argument(
        "--asset-id",
        type=str,
        default=os.environ.get("LODGE_LOAD_ASSET_ID", str(uuid.uuid4())),
        help=(
            "Document workspace UUID to target. Default: a random UUID, "
            "which the realtime sidecar will create on first connection. "
            "Override via LODGE_LOAD_ASSET_ID for a stable target."
        ),
    )
    parser.add_argument(
        "--api-url",
        type=str,
        default=os.environ.get("LODGE_API_URL", DEFAULT_API_URL),
    )
    parser.add_argument(
        "--ws-url",
        type=str,
        default=os.environ.get("LODGE_REALTIME_URL", DEFAULT_WS_URL),
    )
    parser.add_argument(
        "--cookie-file",
        type=str,
        default=os.environ.get("LODGE_AUTH_COOKIE_FILE", "cookies.txt"),
    )
    parser.add_argument(
        "--typer-interval",
        type=float,
        default=DEFAULT_TYPER_INTERVAL_S,
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    result = asyncio.run(
        run(
            api_url=args.api_url,
            ws_url=args.ws_url,
            asset_id=args.asset_id,
            cookie_file=args.cookie_file,
            clients=args.clients,
            duration_s=args.duration,
            typer_interval_s=args.typer_interval,
        )
    )
    print(json.dumps(result.__dict__, indent=2))
    return 0 if result.verdict == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
