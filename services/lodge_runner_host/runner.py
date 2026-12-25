"""The claim loop: poll Lodge for work, run it, back off when idle or unreachable."""

from __future__ import annotations

import os
import threading
from collections.abc import Mapping

from . import __version__
from .capacity import CapacityError, reserve_capacity
from .client import LodgeClient
from .config import HostConfig
from .errors import LodgeRequestError, LodgeUnauthorized, LodgeUnavailable, ProtocolError
from .fsutil import remove_tree
from .inference import run_inference
from .inference_services import load_inference_services
from .job import JobRunner
from .logs import get_logger

log = get_logger(__name__)

EXIT_OK = 0
EXIT_CLAIM_FAILED = 1
EXIT_UNAUTHORIZED = 3


class IdleBackoff:
    """Doubles from the initial delay up to the cap; reset after work."""

    def __init__(self, initial_seconds: float, max_seconds: float) -> None:
        self._initial = initial_seconds
        self._max = max(max_seconds, initial_seconds)
        self._next = initial_seconds

    def next_delay(self) -> float:
        delay = self._next
        self._next = min(self._next * 2, self._max)
        return delay

    def reset(self) -> None:
        self._next = self._initial


class RunnerHost:
    def __init__(
        self,
        config: HostConfig,
        client: LodgeClient,
        shutdown: threading.Event,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._config = config
        self._client = client
        self._shutdown = shutdown
        self._jobs = JobRunner(
            config, client, shutdown, environ if environ is not None else os.environ
        )
        self._idle_reason: str | None = None
        self._idle = IdleBackoff(config.idle_initial_seconds, config.idle_max_seconds)
        self._inference = load_inference_services(config.inference_config, environ or os.environ)

    def remove_stale_runs(self) -> None:
        """Delete run directories left by a previous process (Lodge fails those runs)."""
        runs_dir = self._config.runs_dir
        runs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        for entry in sorted(runs_dir.iterdir()):
            log.info("removing stale run directory %s", entry.name)
            remove_tree(entry)

    def _wait_idle(self, reason: str) -> None:
        delay = self._idle.next_delay()
        report = log.debug if reason == self._idle_reason else log.info
        report("%s; next claim in %.1fs", reason, delay)
        self._idle_reason = reason
        self._shutdown.wait(delay)

    def run(self) -> int:
        """Claim and process runs until shutdown. Returns the process exit code."""
        self.remove_stale_runs()
        log.info(
            "runner host %s polling %s for labels %s",
            __version__,
            self._client.base_url,
            ", ".join(self._config.labels),
        )
        while not self._shutdown.is_set():
            try:
                with reserve_capacity(self._config) as available:
                    capabilities = [
                        service.capability(self._config.gpu_lock_file)
                        for service in self._inference
                    ]
                    body = self._client.claim(
                        self._config.labels,
                        __version__,
                        available=available,
                        inference_capabilities=capabilities,
                    )
                    inference = body is not None and body.get("kind") == "inference"
                    if not available and body is not None and not inference:
                        raise ProtocolError(
                            "Lodge assigned work while the host reported unavailable; "
                            "update the server"
                        )
                    if body is not None:
                        self._idle.reset()
                        self._idle_reason = None
                        if inference:
                            run_inference(
                                body,
                                self._inference,
                                self._client,
                                self._shutdown,
                                self._config.workdir,
                                self._config.gpu_lock_file,
                            )
                        else:
                            self._jobs.run(body)
            except LodgeUnauthorized as exc:
                log.error(
                    "Lodge rejected the runner token (HTTP 401: %s); it was revoked or is "
                    "wrong. Exiting.",
                    exc,
                )
                return EXIT_UNAUTHORIZED
            except (
                LodgeUnavailable,
                LodgeRequestError,
                ProtocolError,
                CapacityError,
                OSError,
            ) as exc:
                if self._config.once:
                    log.error("claim failed: %s", exc)
                    return EXIT_CLAIM_FAILED
                self._wait_idle(f"claim failed ({exc})")
                continue
            if body is None:
                if self._config.once:
                    log.info(
                        "GPU is busy; no work claimed" if not available else "no work available"
                    )
                    return EXIT_OK
                if self._inference:
                    self._shutdown.wait(min(2.0, self._config.idle_initial_seconds))
                else:
                    self._wait_idle(
                        "GPU is busy; work remains queued" if not available else "no work available"
                    )
                continue
            if self._config.once:
                break
        log.info("runner host stopped")
        return EXIT_OK
