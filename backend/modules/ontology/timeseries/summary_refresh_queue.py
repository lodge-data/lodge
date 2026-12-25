"""Coalesce summary refreshes while promoting a waiting interactive read."""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections.abc import Callable
from typing import Any, cast

import redis

from backend.core.jobs import work_priority
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.runtime.fair_turns import INTERACTIVE
from backend.modules.ontology.timeseries.summary_descriptor import optional_uuid
from backend.modules.ontology.timeseries.summary_refresh_state import in_failure_backoff
from backend.modules.ontology.timeseries.summary_subset_index import REGISTRY_PREFIX

logger = logging.getLogger(__name__)
_PROMOTION_TTL_SECONDS = 60
_DELETE_IF_OWNED = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


def queue_key(shape_id: str) -> str:
    return f"{REGISTRY_PREFIX}:{shape_id}:queued"


def promotion_key(shape_id: str) -> str:
    return f"{queue_key(shape_id)}:interactive"


def _live_interactive_marker(value: Any) -> bool:
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if not isinstance(value, str):
        return False
    parts = value.split(":", 2)
    try:
        if len(parts) != 3 or parts[0] != "i":
            return False
        until = float(parts[1])
        return math.isfinite(until) and until > time.time()
    except ValueError:
        return False


def enqueue_summary_refresh(
    descriptor: dict[str, Any],
    *,
    client_factory: Callable[[], redis.Redis],
    registry_index: str,
    queue_ttl_seconds: int,
) -> bool:
    """Queue one refresh, or one interactive promotion of a queued background refresh."""
    shape_id = descriptor.get("_shape_id")
    if not isinstance(shape_id, str) or not shape_id:
        return False
    client: redis.Redis | None = None
    owned_key: str | None = None
    token = uuid.uuid4().hex
    try:
        client = client_factory()
        if in_failure_backoff(client, shape_id):
            # A failed refresh, often a lost database connection, waits out its
            # backoff; re-queueing on every read would retry it immediately.
            return False
        queued = queue_key(shape_id)
        until = work_priority.current_interactive_until()
        interactive = work_priority.message_priority({work_priority.OPTION: until}) == INTERACTIVE
        token = f"i:{until}:{token}" if interactive else f"b:{token}"
        if client.set(queued, token, nx=True, ex=queue_ttl_seconds):
            owned_key = queued
        else:
            current = client.get(queued)
            if not interactive or _live_interactive_marker(current):
                return False
            promoted = promotion_key(shape_id)
            if not client.set(promoted, token, nx=True, ex=_PROMOTION_TTL_SECONDS):
                return False
            owned_key = promoted
        client.zadd(registry_index, {shape_id: time.time_ns() / 1_000_000_000})
        from backend.workers.ontology_summary import refresh_summary_projection

        branch_id = optional_uuid(descriptor.get("branch_id"))
        with selected_branch_scope(branch_id):
            refresh_summary_projection.send_with_options(
                args=(descriptor, cast(str | None, descriptor.get("branch_id"))),
                tenant_id=descriptor.get("tenant_id"),
            )
        return True
    except (ImportError, OSError, RuntimeError, TypeError, ValueError, redis.RedisError) as exc:
        if client is not None and owned_key is not None:
            try:
                client.eval(_DELETE_IF_OWNED, 1, owned_key, token)
            except (OSError, redis.RedisError) as cleanup_error:
                logger.warning("Summary queue cleanup failed (%s)", type(cleanup_error).__name__)
        logger.warning("Summary refresh enqueue skipped (%s)", type(exc).__name__)
        return False


__all__ = ["enqueue_summary_refresh", "promotion_key", "queue_key"]
