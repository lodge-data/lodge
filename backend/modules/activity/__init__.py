"""Activity feed — a reader view over the DomainEvent log.

``domain_events`` is the single event stream (actor_id, verb,
asset_kind, asset_id, project_id, payload, emitted_at). A dedicated
``activity_event`` table would have the same shape — so rather than
duplicating the data, this module presents DomainEvent rows through
activity-feed-shaped queries.

The APIs (:mod:`backend.api.activity`) layer on top of this module
to surface per-project / per-asset / "mine" feeds.
"""

from backend.modules.activity.active_work import ActiveWork, list_active_work
from backend.modules.activity.service import (
    ActivityCursor,
    ActivityPage,
    list_activity,
)

__all__ = [
    "ActiveWork",
    "ActivityCursor",
    "ActivityPage",
    "list_active_work",
    "list_activity",
]
