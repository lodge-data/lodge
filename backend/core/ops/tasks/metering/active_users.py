"""Scheduled active-users gauge sampler.

Hourly tick. Counts distinct ``actor_id`` rows on
``domain_events`` within the trailing
``settings.active_users_window_hours`` window (default 24h) per
tenant, writes one ``active_users`` event per tenant. No-op when
``settings.metering_enabled=false``.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.modules.metering.active_users_sampler import sample_active_users

logger = logging.getLogger(__name__)


def run_scheduled_active_users_metering(session: Session) -> None:
    counts = sample_active_users(session)
    if counts:
        logger.info(
            "Scheduled active_users sample: %d tenant(s) recorded, total=%d",
            len(counts),
            sum(counts.values()),
        )
