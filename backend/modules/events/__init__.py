"""Unified event bus for service-layer mutations.

:mod:`backend.modules.events.bus` defines :func:`publish` and
:func:`subscribe`. Every state-changing operation publishes a
:class:`~backend.models.events.domain_events.DomainEvent`; downstream projections
(activity feed, search indexer, lineage watcher, webhook dispatcher)
subscribe in-process or tail the ``domain_events`` table.
"""

from backend.modules.events.bus import (
    EventHandler,
    build_domain_event,
    emit_domain_event,
    publish,
    publish_and_persist,
    subscribe,
    subscription,
)

__all__ = [
    "EventHandler",
    "build_domain_event",
    "emit_domain_event",
    "publish",
    "publish_and_persist",
    "subscribe",
    "subscription",
]
