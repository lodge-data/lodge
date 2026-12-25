"""Saved-search alerts.

The CRUD store lives at :mod:`backend.api.search.saved`;
this module owns the scheduler-side alerting: replay each enabled
saved search on a tick, diff the hits against the row's
``last_seen_asset_ids`` snapshot, emit a notification per saved
search per tick when there are new matches.
"""

from backend.modules.saved_searches.alerts import (
    AlertEvalResult,
    SearchRunner,
    dispatch_saved_search_alerts,
    evaluate_saved_search,
)

__all__ = [
    "AlertEvalResult",
    "SearchRunner",
    "dispatch_saved_search_alerts",
    "evaluate_saved_search",
]
