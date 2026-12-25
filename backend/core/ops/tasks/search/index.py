"""Scheduled search indexer — sweeps the domain-event stream and
writes/updates OpenSearch docs for every distinct asset touched in
the lookback window.

No-op when OpenSearch is disabled (``get_search_client()`` returns
None); the task wrapper is invoked unconditionally so operators can
flip ``opensearch_enabled`` at runtime without restarting the
scheduler.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.clients.search import get_search_client
from backend.modules.search import dispatch_recent_events

logger = logging.getLogger(__name__)


def run_scheduled_search_index(session: Session) -> None:
    # Pass the client through unconditionally — dispatch_recent_events
    # treats ``client=None`` as its documented no-op path. An extra
    # null-check here would bypass future pre/post-dispatch logic the
    # indexer may add (metrics counters, fallback indexing, etc).
    result = dispatch_recent_events(session, get_search_client())
    if result.indexed or result.deleted or result.failed:
        logger.info(
            "Scheduled search index: indexed=%d deleted=%d skipped=%d failed=%d",
            result.indexed,
            result.deleted,
            result.skipped,
            result.failed,
        )
