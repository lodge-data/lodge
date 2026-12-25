"""Scheduled saved-search alerts.

Replays each ``alert_enabled`` saved search via the OpenSearch
service, diffs hits against the row's ``last_seen_asset_ids``
snapshot, emits a notification + DomainEvent for each search
that has new matches this tick.

Per-tick caps + per-row fail isolation live in
:mod:`backend.modules.saved_searches.alerts`.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.saved_searches import dispatch_saved_search_alerts

logger = logging.getLogger(__name__)


def run_scheduled_saved_search_alerts(session: Session) -> None:
    stats = dispatch_saved_search_alerts(session)
    logger.info(
        "Scheduled saved-search alerts: considered=%d notified=%d new_hits=%d failures=%d",
        stats["searches_considered"],
        stats["searches_notified"],
        stats["new_hits_total"],
        stats["failures"],
    )
    if stats["searches_notified"] > 0 or stats["failures"] > 0:
        # Audit only when something actually happened — a quiet tick
        # over an empty enabled-saved-searches set shouldn't spam
        # the audit log every 5 minutes.
        record_event(
            session=session,
            event_type="saved_search.alerts.scheduled",
            actor=None,
            actor_email="scheduler",
            details=stats,
        )
