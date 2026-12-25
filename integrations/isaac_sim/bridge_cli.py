"""Command-line configuration for the local Isaac task bridge."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

try:
    from .bridge_protocol import executable_path, validate_bind_host
except ImportError:
    from bridge_protocol import executable_path, validate_bind_host

RUNNER_OPTIONS = {
    "isaac.franka.pick_place.v1": (
        "pick_place_runner",
        "--pick-place-runner",
        "franka_pick_place.py",
    ),
    "isaac.franka.open_drawer.v1": (
        "drawer_runner",
        "--drawer-runner",
        "franka_open_drawer.py",
    ),
    "isaac.franka.learned_open_drawer.v1": (
        "learned_drawer_runner",
        "--learned-drawer-runner",
        "franka_drawer.py",
    ),
    "isaac.franka.recorded_open_drawer.v1": (
        "recorded_drawer_runner",
        "--recorded-drawer-runner",
        "franka_drawer.py",
    ),
    "isaac.articulation.command.v1": (
        "articulation_runner",
        "--articulation-runner",
        "articulation_command.py",
    ),
    "isaac.vacuum.transfer.v1": (
        "vacuum_runner",
        "--vacuum-runner",
        "vacuum_transfer.py",
    ),
    "isaac.franka.bound_transfer.v1": (
        "franka_bound_transfer_runner",
        "--franka-bound-transfer-runner",
        "franka_bound_transfer.py",
    ),
    "isaac.h1.navigate.v1": (
        "h1_navigate_runner",
        "--h1-navigate-runner",
        "h1_navigate.py",
    ),
    "isaac.world.observe.v1": (
        "world_observe_runner",
        "--world-observe-runner",
        "world_observe.py",
    ),
}


def main(*, task_store_type: Any, server_type: Any) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8211)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--isaac-python", type=Path, required=True)
    parser.add_argument("--max-input-bytes", type=int, default=512 * 1024 * 1024)
    parser.add_argument("--max-output-bytes", type=int, default=512 * 1024 * 1024)
    parser.add_argument("--startup-timeout-seconds", type=float, default=90.0)
    parser.add_argument("--startup-retry-limit", type=int, default=1)
    parser.add_argument("--execution-timeout-seconds", type=float, default=1_800.0)
    for _destination, flag, filename in RUNNER_OPTIONS.values():
        parser.add_argument(flag, type=Path, default=Path(__file__).with_name(filename))
    args = parser.parse_args()
    if args.startup_timeout_seconds < 10:
        parser.error("startup timeout must be at least 10 seconds")
    if not 0 <= args.startup_retry_limit <= 3:
        parser.error("startup retry limit must be between 0 and 3")
    if args.execution_timeout_seconds < 60:
        parser.error("execution timeout must be at least 60 seconds")

    try:
        bind_host = validate_bind_host(args.host)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    token = os.environ.get("LODGE_ISAAC_BRIDGE_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("LODGE_ISAAC_BRIDGE_TOKEN must contain at least 32 characters")
    runners = {
        task_type: getattr(args, destination).resolve()
        for task_type, (destination, _flag, _filename) in RUNNER_OPTIONS.items()
    }
    for path, label in (
        (args.isaac_python, "Isaac Python launcher"),
        *[(runner, f"{task_type} runner") for task_type, runner in runners.items()],
    ):
        if not path.is_file():
            raise SystemExit(f"{label} does not exist: {path}")
    store = task_store_type(
        state_dir=args.state_dir.resolve(),
        isaac_python=executable_path(args.isaac_python),
        runners=runners,
        max_input_bytes=args.max_input_bytes,
        max_output_bytes=args.max_output_bytes,
        startup_timeout_seconds=args.startup_timeout_seconds,
        startup_retry_limit=args.startup_retry_limit,
        execution_timeout_seconds=args.execution_timeout_seconds,
    )
    server = server_type((bind_host, args.port), store=store, token=token)
    print(f"Lodge Isaac bridge listening on http://{bind_host}:{args.port}", flush=True)
    server.serve_forever()


__all__ = ["RUNNER_OPTIONS", "main"]
