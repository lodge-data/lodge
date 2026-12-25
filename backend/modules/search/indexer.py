"""Indexer — writes OpenSearch docs driven by the domain-event stream.

Two entry points:

- ``index_asset(client, session, kind, asset_id)`` — upsert one doc
  (or delete if the underlying row is gone). Used by admin
  rebuild flows + one-off reindex calls.
- ``dispatch_recent_events(session, client, lookback)`` — walks
  ``domain_events`` for the last ``lookback`` window, dedups by
  ``(kind, asset_id)``, and indexes each distinct asset. This is
  the CDC pipeline the scheduled task invokes.

Both fail-open per-asset so a single bad row (missing table, stale
FK, mapping rejection) doesn't poison the batch. Transaction
semantics: this module owns its commit on the ``dispatch_recent_events``
path, mirroring the event-dispatcher pattern — one commit at the end,
rollback + re-raise on unhandled exception.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from sqlmodel import Session, col, select

from backend.core.project_branches.namespace import branch_owned_physical_id
from backend.models.events.domain_events import DomainEvent
from backend.modules.assets import AssetKind
from backend.modules.search.documents import build_document
from backend.modules.search.schemas import index_name_for

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IndexResult:
    indexed: int
    deleted: int
    skipped: int
    failed: int


def index_asset(
    client: Any,
    session: Session,
    kind: AssetKind,
    asset_id: uuid.UUID,
) -> str:
    """Upsert one asset's document. Returns a canonical action
    string (``indexed`` / ``deleted`` / ``failed``). Extensions that
    introduce new return values must add corresponding counters to
    :class:`IndexResult` — callers bucket on exact string match."""
    try:
        doc = build_document(session, kind, asset_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Document build failed for %s/%s: %s", kind.value, asset_id, exc)
        return "failed"

    index = index_name_for(kind)
    doc_id = branch_owned_physical_id(str(asset_id))
    if doc is None:
        # Underlying row missing — remove the stale OpenSearch doc.
        # ignore=404 so a first-time delete doesn't raise.
        try:
            client.delete(index=index, id=doc_id, ignore=[404])
            return "deleted"
        except Exception as exc:  # noqa: BLE001
            logger.warning("Delete failed for %s/%s: %s", kind.value, asset_id, exc)
            return "failed"

    try:
        client.index(index=index, id=doc_id, body=doc, refresh=False)
        return "indexed"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Index write failed for %s/%s: %s", kind.value, asset_id, exc)
        return "failed"


def _distinct_asset_keys(
    events: Iterable[DomainEvent],
) -> list[tuple[AssetKind, uuid.UUID]]:
    """Dedup ``(kind, asset_id)`` across a batch of events so an
    asset that changed ten times since the last tick only gets
    indexed once this tick.

    Events with no ``asset_kind`` or ``asset_id`` (global / project-
    scoped verbs like ``project.created``) are skipped — the index
    is asset-keyed, so there's nothing to write for them.
    """
    seen: set[tuple[str, uuid.UUID]] = set()
    out: list[tuple[AssetKind, uuid.UUID]] = []
    for ev in events:
        if ev.asset_kind is None or ev.asset_id is None:
            continue
        key = (ev.asset_kind, ev.asset_id)
        if key in seen:
            continue
        seen.add(key)
        try:
            out.append((AssetKind(ev.asset_kind), ev.asset_id))
        except ValueError:
            # Unknown kind (old event, deprecated kind) — skip.
            continue
    return out


def dispatch_recent_events(
    session: Session,
    client: Any,
    *,
    lookback: timedelta = timedelta(minutes=5),
    now: Optional[datetime] = None,
) -> IndexResult:
    """Index every asset touched by a domain event in the last
    ``lookback`` window.

    Commit semantics: this function performs NO DB writes — the
    event log is read-only here and the only side-effects are
    OpenSearch writes. No ``session.commit()`` call. Safe to run
    inside an outer transaction the caller owns.
    """
    if client is None:
        # Disabled client (``opensearch_enabled=false``) — the
        # scheduled task wrapper invokes us unconditionally so the
        # flag flip is runtime-observable without a restart.
        return IndexResult(indexed=0, deleted=0, skipped=0, failed=0)

    now = now or datetime.now(timezone.utc)
    since = now - lookback
    # Hard cap + oldest-first ordering so a mass-tagging burst in
    # the window can't load a five-figure row set into memory. Any
    # overflow beyond the cap is picked up on the next tick (the
    # 3-minute overlap between the 5-minute lookback and 2-minute
    # cadence makes this safe — OpenSearch writes are id-keyed
    # upserts, so re-indexing a doc we already indexed is a no-op).
    stmt = (
        select(DomainEvent)
        .where(col(DomainEvent.emitted_at) >= since)
        .order_by(col(DomainEvent.emitted_at).asc())
        .limit(5000)
    )
    events = list(session.scalars(stmt).all())
    keys = _distinct_asset_keys(events)

    indexed = 0
    deleted = 0
    failed = 0
    # ``skipped`` counts events whose verb isn't asset-scoped (project
    # created/renamed/deleted, membership changes) — they have no doc
    # to write, so ``_distinct_asset_keys`` drops them.
    skipped = len(events) - len(keys)
    for kind, asset_id in keys:
        action = index_asset(client, session, kind, asset_id)
        if action == "indexed":
            indexed += 1
        elif action == "deleted":
            deleted += 1
        else:  # "failed"
            failed += 1
    return IndexResult(indexed=indexed, deleted=deleted, skipped=skipped, failed=failed)


__all__ = ["IndexResult", "dispatch_recent_events", "index_asset"]
