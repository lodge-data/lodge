"""Wait out a scale-to-zero model app's cold start for one configured M3 scoring call.

A Main-owned M3 deployment runs on Azure Container Apps with zero minimum
replicas. The first request after idle wakes it, but the replica needs about
8-10 minutes (image pull, then vLLM loading weights) before it can answer, and
the ingress gives up on that first request first. Without a wait, every run
that found the model asleep failed on its first batch.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from backend.modules.modeling.azure_container_apps import (
    AzureContainerAppsRequestError,
    probe_model_health,
)
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError

logger = logging.getLogger(__name__)

#: Twice the "around 10 minutes" the run page promises for a cold start, so a slow image pull or
#: weight load still fits. Not ready after this long, the app is broken, not starting.
COLD_START_WAIT_SECONDS = 1200.0
COLD_START_PROBE_INTERVAL_SECONDS = 15.0
#: Attempts per batch, the first included. One failure is the cold start; a
#: second covers a replica replaced right after it reported ready. A batch the
#: app still cannot answer after that is not waiting on a cold start.
COLD_START_ATTEMPTS = 3


class ModelColdStartGate:
    """Shared by every batch thread of one scorer, so one thread probes at a time.

    The first thread whose request found no serving replica polls the app's
    health until it reports ready. Threads that failed alongside it queue on
    the lock and, once it is released, see a ready app on their first probe.
    The budget runs from the first failed probe of an episode, so queued
    threads share it instead of each starting a fresh 20 minutes.
    """

    def __init__(
        self,
        fqdn: str,
        *,
        on_wait: Callable[[], None] | None = None,
        on_starting: Callable[[], None] | None = None,
        on_ready: Callable[[], None] | None = None,
    ) -> None:
        self._fqdn = fqdn
        self._on_wait = on_wait or (lambda: None)
        self._on_starting = on_starting
        self._on_ready = on_ready
        self._lock = threading.Lock()
        self._episode_started: float | None = None

    def wait_until_ready(self, failure: str) -> None:
        """Return once the app reports ready, or hold the run past the budget.

        ``on_wait`` runs on entry too, so a retry against a warm app, which
        never sleeps, still observes an operator cancel.
        """

        self._on_wait()
        with self._lock:
            while not self._ready():
                now = time.monotonic()
                if self._episode_started is None:
                    self._episode_started = now
                    logger.info(
                        "configured M3 app %s is not serving (%s); waiting up to %.0f s",
                        self._fqdn,
                        failure,
                        COLD_START_WAIT_SECONDS,
                    )
                    if self._on_starting is not None:
                        self._on_starting()
                waited = now - self._episode_started
                if waited + COLD_START_PROBE_INTERVAL_SECONDS > COLD_START_WAIT_SECONDS:
                    raise AdjudicatorFailedError(
                        f"The configured M3 model did not become ready within {waited / 60:.0f} "
                        f"minutes of its first failed request ({failure}); holding the run "
                        "without falling back to another scorer. Check the model deployment, "
                        "then run again"
                    )
                self._on_wait()
                time.sleep(COLD_START_PROBE_INTERVAL_SECONDS)
            if self._episode_started is not None:
                self._episode_started = None
                if self._on_ready is not None:
                    self._on_ready()

    def _ready(self) -> bool:
        try:
            health = probe_model_health(self._fqdn)
        except AzureContainerAppsRequestError:
            # A 200 without a health document: something answered, but not a
            # loaded model server.
            return False
        return health is not None and health.get("status") == "ready"


__all__ = [
    "COLD_START_ATTEMPTS",
    "COLD_START_PROBE_INTERVAL_SECONDS",
    "COLD_START_WAIT_SECONDS",
    "ModelColdStartGate",
]
