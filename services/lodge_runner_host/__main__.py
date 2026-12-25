"""Command line entry point: python -m lodge_runner_host --url ... --label ... --env ..."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NoReturn

import httpx

from . import __version__
from .client import LodgeClient
from .config import (
    TOKEN_ENV_VAR,
    ConfigError,
    HostConfig,
    load_token,
    parse_environments,
    prepare_workdir,
    validate_base_url,
    validate_idle_max,
)
from .logs import configure_logging, get_logger
from .runner import RunnerHost

log = get_logger("lodge_runner_host")

EXIT_CONFIG_ERROR = 2


class _ArgumentParser(argparse.ArgumentParser):
    """Argument errors never echo argument values (a token pasted by mistake stays secret)."""

    def error(self, message: str) -> NoReturn:
        if message.startswith("unrecognized arguments"):
            message = "unrecognized arguments (values not shown)"
        self.print_usage(sys.stderr)
        self.exit(EXIT_CONFIG_ERROR, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="python -m lodge_runner_host",
        description="Pull model runs from Lodge and execute them on this host.",
        allow_abbrev=False,
    )
    parser.add_argument("--url", required=True, help="Lodge origin, e.g. https://lodge.example.com")
    parser.add_argument(
        "--token-file",
        type=Path,
        help=f"file holding the runner token (mode 600); or set {TOKEN_ENV_VAR}",
    )
    parser.add_argument(
        "--label", action="append", default=[], required=True, help="runner label to serve"
    )
    parser.add_argument(
        "--env",
        action="append",
        default=[],
        required=True,
        metavar="LABEL=PYTHON",
        help="python executable for a label",
    )
    parser.add_argument("--workdir", type=Path, required=True, help="scratch directory for runs")
    parser.add_argument(
        "--inference-config",
        type=Path,
        help="explicit loopback inference services and independently pinned model specifications",
    )
    parser.add_argument(
        "--idle-max-seconds",
        type=float,
        default=30.0,
        help="maximum delay between claims while idle (default 30)",
    )
    parser.add_argument(
        "--gpu-lock-file", type=Path, help="shared advisory GPU lock held while executing a run"
    )
    parser.add_argument(
        "--min-free-gpu-memory-mib",
        type=int,
        default=0,
        help="minimum free NVIDIA GPU memory required before claiming work",
    )
    parser.add_argument("--once", action="store_true", help="process at most one claim, then exit")
    parser.add_argument("--version", action="version", version=__version__)
    return parser


def _reject_token_arguments(argv: Sequence[str]) -> None:
    for arg in argv:
        name = arg.split("=", 1)[0]
        if name.startswith("--token") and name != "--token-file":
            raise ConfigError(
                f"the runner token is never accepted on the command line; use --token-file "
                f"or the {TOKEN_ENV_VAR} environment variable"
            )


def build_config(args: argparse.Namespace, environ: Mapping[str, str]) -> HostConfig:
    return HostConfig(
        base_url=validate_base_url(args.url),
        token=load_token(args.token_file, dict(environ)),
        environments=parse_environments(args.label, args.env),
        workdir=prepare_workdir(args.workdir),
        inference_config=args.inference_config,
        idle_max_seconds=validate_idle_max(args.idle_max_seconds),
        once=args.once,
        gpu_lock_file=args.gpu_lock_file,
        min_free_gpu_memory_mib=args.min_free_gpu_memory_mib,
    )


_HANDLED_SIGNALS = (signal.SIGTERM, signal.SIGINT)


def _install_signal_handlers(shutdown: threading.Event) -> dict[int, object]:
    """Route SIGTERM/SIGINT to `shutdown`; return the previous handlers."""

    def handle(signum: int, _frame: object) -> None:
        log.info(
            "received %s; stopping the current run and shutting down", signal.Signals(signum).name
        )
        shutdown.set()

    return {signum: signal.signal(signum, handle) for signum in _HANDLED_SIGNALS}


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    shutdown: threading.Event | None = None,
) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    configure_logging()
    try:
        _reject_token_arguments(argv)
        args = build_parser().parse_args(argv)
        config = build_config(args, environ)
    except SystemExit as exc:  # argparse --help, --version, and usage errors
        return exc.code if isinstance(exc.code, int) else EXIT_CONFIG_ERROR
    except ConfigError as exc:
        print(f"lodge_runner_host: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    shutdown = shutdown or threading.Event()
    previous_handlers: dict[int, object] = {}
    if threading.current_thread() is threading.main_thread():
        previous_handlers = _install_signal_handlers(shutdown)
    client = LodgeClient(
        config.base_url,
        config.token,
        config.retry,
        transport=transport,
        connect_timeout=config.connect_timeout_seconds,
        read_timeout=config.read_timeout_seconds,
    )
    try:
        return RunnerHost(config, client, shutdown, environ).run()
    except ConfigError as exc:
        log.error("%s", exc)
        return EXIT_CONFIG_ERROR
    finally:
        client.close()
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)  # type: ignore[arg-type]


if __name__ == "__main__":
    sys.exit(main())
