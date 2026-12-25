"""Expose ready work to Azure's Job scalers while executions are busy."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import redis

from backend.config import settings
from backend.core.ops.queue_admission import pause_key
from backend.core.ops.worker_capacity_signal import capacity_key, valid_execution_name
from backend.core.ops.worker_job import GENERAL_QUEUES, MATERIALIZATION_QUEUES
from backend.modules.metering.azure_worker_recovery import _credential, _resource_id

logger = logging.getLogger(__name__)

# The release tool watches this list with the same target as the ready queues.
# It contains only capacity tokens, never broker messages. Contract tests pin
# both the spelling and the target to the deployed Job topology.
SIGNAL_QUEUE = "general-ready-demand"
SIGNAL_TARGET = 8
GENERAL_JOB_FENCE = "lodge-general-job"
MATERIALIZATION_SIGNAL_QUEUE = "materialization-ready-demand"
MATERIALIZATION_JOB_FENCE = "lodge-materialization-job"
POLL_SECONDS = 5
SIGNAL_TTL_SECONDS = 30
MAX_ERROR_BACKOFF_SECONDS = 60
MAX_SIGNAL_EXECUTIONS = 100
STARTUP_TIMEOUT_SECONDS = 60
_TERMINAL = frozenset({"Succeeded", "Failed", "Stopped"})
_MAX_PAGES = 20

# A ready message can disappear while Azure is queried. Recheck it atomically
# with the signal write so an empty queue cannot cause unnecessary scale-out.
_PUBLISH = """
local ready = 0
if redis.call('EXISTS', KEYS[2]) == 1 then
  redis.call('DEL', KEYS[1])
  return 0
end
for i = 3, #KEYS do
  ready = math.min(ready + redis.call('LLEN', KEYS[i]), tonumber(ARGV[3]))
end
redis.call('DEL', KEYS[1])
if ready == 0 then return 0 end
local demand = math.max(0, ready - tonumber(ARGV[4]))
for i = 1, tonumber(ARGV[1]) + demand do redis.call('RPUSH', KEYS[1], '1') end
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
return 1
"""


def _collection_path(job: str) -> str | None:
    resource = _resource_id(
        {"provider": "azure_container_apps", "job": job, "execution": "scale-probe"}
    )
    return resource.rsplit("/", 1)[0] if resource else None


def _running_executions(path: str) -> list[tuple[str | None, datetime | None]]:
    """List nonterminal execution identities and starts from trusted Azure pages."""
    origin = "https://management.azure.com"
    token = _credential().get_token(f"{origin}/.default").token
    url = f"{origin}{path}"
    executions: list[tuple[str | None, datetime | None]] = []
    with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
        for page in range(_MAX_PAGES):
            response = client.get(
                url,
                params={"api-version": "2025-01-01"} if page == 0 else None,
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict) or not isinstance(body.get("value"), list):
                raise ValueError("Azure returned an invalid job execution page")
            for item in body["value"]:
                if not isinstance(item, dict) or not isinstance(item.get("properties"), dict):
                    raise ValueError("Azure returned an invalid job execution")
                properties = item["properties"]
                if properties.get("status") not in _TERMINAL:
                    name = item.get("name")
                    if not valid_execution_name(name):
                        logger.warning("Azure returned a job execution without a valid name")
                        name = None
                    started = properties.get("startTime")
                    timestamp: datetime | None = None
                    try:
                        parsed = datetime.fromisoformat(started.replace("Z", "+00:00"))
                        if parsed.utcoffset() is not None:
                            timestamp = parsed
                        else:
                            logger.warning("Azure job execution start time has no timezone")
                    except (AttributeError, TypeError, ValueError):
                        logger.warning("Azure returned a job execution without a valid start time")
                    executions.append((name, timestamp if name is not None else None))
            next_link = body.get("nextLink")
            if not next_link:
                return executions
            if not isinstance(next_link, str):
                raise ValueError("Azure returned an invalid continuation link")
            parts = urlsplit(next_link)
            if (
                parts.scheme != "https"
                or parts.netloc != "management.azure.com"
                or parts.path.lower() != path.lower()
                or parts.fragment
            ):
                raise ValueError("Azure returned an untrusted continuation link")
            url = next_link
    raise ValueError("Azure job execution pagination exceeded its bound")


def _available_capacity(
    client: redis.Redis,
    namespace: str,
    executions: list[tuple[str | None, datetime | None]],
    target: int = SIGNAL_TARGET,
) -> int:
    """Count reported free slots and temporarily reserve slots for starting workers."""
    named = [name for name, _ in executions if name is not None]
    values = (
        cast(list[Any], client.mget([capacity_key(namespace, name) for name in named]))
        if named
        else []
    )
    reported = dict(zip(named, values, strict=True))
    cutoff = datetime.now(UTC) - timedelta(seconds=STARTUP_TIMEOUT_SECONDS)
    available = 0
    for name, started in executions:
        raw = reported.get(name) if name is not None else None
        try:
            slots = int(raw) if raw is not None else None
        except (TypeError, ValueError):
            slots = None
        if slots is not None and 0 <= slots <= target:
            available += slots
        elif started is not None and started > cutoff:
            available += target
    return available


def refresh_scale_signal(client: redis.Redis, namespace: str, path: str) -> bool:
    """Request capacity for ready deliveries beyond Azure's running count."""
    return _refresh_scale_signal(
        client, namespace, path, SIGNAL_QUEUE, GENERAL_QUEUES, GENERAL_JOB_FENCE, SIGNAL_TARGET
    )


def refresh_materialization_scale_signal(client: redis.Redis, namespace: str, path: str) -> bool:
    """Request another materialization execution when a busy worker hides ready work."""
    return _refresh_scale_signal(
        client,
        namespace,
        path,
        MATERIALIZATION_SIGNAL_QUEUE,
        MATERIALIZATION_QUEUES,
        MATERIALIZATION_JOB_FENCE,
        1,
    )


def _refresh_scale_signal(
    client: redis.Redis,
    namespace: str,
    path: str,
    signal_queue: str,
    queue_names: frozenset[str],
    fence: str,
    target: int,
) -> bool:
    signal = f"{namespace}:{signal_queue}"
    queues = [f"{namespace}:{queue}" for queue in sorted(queue_names)]
    lengths = client.pipeline(transaction=False)
    pause = pause_key(fence)
    lengths.exists(pause)
    for queue in queues:
        lengths.llen(queue)
    paused, *ready_lengths = lengths.execute()
    if paused or not any(ready_lengths):
        client.delete(signal)
        return False
    executions = _running_executions(path)
    available = _available_capacity(client, namespace, executions, target)
    # KEDA subtracts running executions from the largest queue signal.
    # Subtract reported free slots and workers still starting from the ready
    # backlog. A newly started worker reporting no free slots can immediately
    # trigger more capacity; an initializing worker gets a bounded startup wait.
    # Lua recounts ready deliveries at publication and caps synthetic tokens.
    base = min(len(executions), MAX_SIGNAL_EXECUTIONS) * target
    return bool(
        client.eval(
            _PUBLISH,
            len(queues) + 2,
            signal,
            pause,
            *queues,
            str(base),
            str(SIGNAL_TTL_SECONDS),
            str(MAX_SIGNAL_EXECUTIONS * target),
            str(available),
        )
    )


def start_scale_monitor() -> Callable[[], None]:
    """Start the scheduler's bounded signal loop when a reviewed Job is configured."""
    return _start_monitor(settings.general_workers_job, SIGNAL_QUEUE, refresh_scale_signal)


def start_materialization_scale_monitor() -> Callable[[], None]:
    """Start the isolated materialization lane's bounded demand signal."""
    return _start_monitor(
        settings.materialization_workers_job,
        MATERIALIZATION_SIGNAL_QUEUE,
        refresh_materialization_scale_signal,
    )


def _start_monitor(
    job: str, signal_queue: str, refresh: Callable[[redis.Redis, str, str], bool]
) -> Callable[[], None]:
    if not job:
        return lambda: None
    path = _collection_path(job)
    if path is None:
        logger.error("Worker scaling disabled: Job is not in the recovery allowlist")
        return lambda: None
    stop = threading.Event()

    def run() -> None:
        client = redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        delay = POLL_SECONDS
        try:
            while not stop.is_set():
                try:
                    refresh(client, settings.worker_broker_namespace, path)
                    delay = POLL_SECONDS
                except Exception:
                    # The signal expires even if Redis cannot be reached here.
                    logger.exception("Could not refresh worker scaling signal %s", signal_queue)
                    try:
                        client.delete(f"{settings.worker_broker_namespace}:{signal_queue}")
                    except redis.RedisError:
                        logger.warning("Could not clear worker scaling signal %s", signal_queue)
                    delay = min(delay * 2, MAX_ERROR_BACKOFF_SECONDS)
                stop.wait(delay)
        finally:
            client.close()

    thread = threading.Thread(target=run, name=f"{signal_queue}-scaling", daemon=True)
    thread.start()

    def close() -> None:
        stop.set()
        thread.join(timeout=12)
        if thread.is_alive():
            logger.warning("General worker scaling monitor did not stop promptly")

    return close
