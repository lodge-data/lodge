"""Briefly wait for interactive record holds to clear after an operation commits.

A newly created record or first branch working copy is held from other
transactions until access classification classifies it (migration 0888). Without
a brief kick-and-wait, an interactive caller's immediate follow-up read (such as
re-reading the entity it just updated on a branch) sees the record hidden by
row-level security. When nothing is held, this costs one indexed lookup.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Iterable
from typing import Any

from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.record_holds import held_ids

logger = logging.getLogger(__name__)

HOLD_WAIT_SECONDS = 3.0
_FIRST_POLL_SECONDS = 0.02
_MAX_POLL_SECONDS = 0.25
_CONCURRENT_WAITS = 8
_waits = threading.BoundedSemaphore(_CONCURRENT_WAITS)


def _still_held(
    tenant_id: uuid.UUID | None, kind: AssetKind, asset_ids: list[str]
) -> set[uuid.UUID]:
    with get_session() as session, tenant_scope(tenant_id):
        return held_ids(session, kind, asset_ids)


def wait_for_record_holds(
    tenant_id: uuid.UUID | None,
    kind: AssetKind,
    asset_ids: Iterable[str | uuid.UUID],
) -> None:
    """Kick the interactive held-record lane and wait briefly until holds clear."""
    ids = list(dict.fromkeys(str(item) for item in asset_ids if item))
    if not ids:
        return
    try:
        _wait(tenant_id, kind, ids)
    except Exception:
        logger.exception("record hold wait failed for %s (%d ids)", kind.value, len(ids))


def _wait(tenant_id: uuid.UUID | None, kind: AssetKind, ids: list[str]) -> None:
    if not _still_held(tenant_id, kind, ids):
        return
    from backend.workers.access_governance import kick_held_records

    kick_held_records()
    if not _waits.acquire(blocking=False):
        return
    try:
        deadline = time.monotonic() + HOLD_WAIT_SECONDS
        delay = _FIRST_POLL_SECONDS
        while _still_held(tenant_id, kind, ids):
            if time.monotonic() >= deadline:
                logger.warning("record hold wait timed out for %s (%d ids)", kind.value, len(ids))
                return
            time.sleep(delay)
            delay = min(delay * 2, _MAX_POLL_SECONDS)
    finally:
        _waits.release()


def wait_for_run_entity_holds(result: Any) -> None:
    """Wait briefly for entity access holds created by a succeeded operation run."""
    if getattr(result, "status", None) != "succeeded":
        return
    ids: list[str | uuid.UUID] = []
    target_id = getattr(result, "target_entity_id", None)
    if target_id is not None:
        ids.append(target_id)
    for extra in getattr(result, "target_entity_ids", None) or ():
        ids.append(extra)
    wait_for_record_holds(getattr(result, "tenant_id", None), AssetKind.ENTITY, ids)


__all__ = ["HOLD_WAIT_SECONDS", "wait_for_record_holds", "wait_for_run_entity_holds"]
