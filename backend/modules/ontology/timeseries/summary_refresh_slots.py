"""Fleet-wide cap on concurrent summary projection refreshes.

A refresh runs bounded but memory-heavy cohort aggregation in Postgres. Each
consumer of the ``ontology_summary`` queue (the warm worker and every general
job execution) would otherwise run its own refresh at the same time, so one
bulk data change across many shapes multiplied into enough simultaneous
aggregations to exhaust database memory.

The cap is a fixed set of Redis slot keys shared by every process. A slot is a
token-owned, renewed :class:`SummaryWorkerLease`, so a process that dies stops
renewing and its slot expires within ``LEASE_SECONDS``. A refresh that finds
every slot taken does not wait: the caller releases its delivery and the shape
stays due, so the next scheduled sweep queues it again.
"""

from __future__ import annotations

import random

import redis

from backend.config import settings
from backend.modules.ontology.timeseries.summary_subset_index import REGISTRY_PREFIX
from backend.modules.ontology.timeseries.summary_worker_lease import SummaryWorkerLease

SLOT_KEY_PREFIX = f"{REGISTRY_PREFIX}:refresh-slot"


def slot_keys() -> list[str]:
    return [
        f"{SLOT_KEY_PREFIX}:{index}" for index in range(settings.ontology_summary_refresh_slots)
    ]


def acquire_refresh_slot(client: redis.Redis) -> SummaryWorkerLease | None:
    """Take one free fleet-wide refresh slot, or return None when all are held."""

    keys = slot_keys()
    # Random probe order spreads contention instead of always racing on slot 0.
    random.shuffle(keys)
    for key in keys:
        slot = SummaryWorkerLease(client, key)
        if slot.acquire():
            return slot
    return None


__all__ = ["SLOT_KEY_PREFIX", "acquire_refresh_slot", "slot_keys"]
