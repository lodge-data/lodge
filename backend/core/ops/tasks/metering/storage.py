"""Scheduled storage-bytes gauge sampler.

Reads the configured object-storage backend's aggregate usage
once per tick and writes one ``storage_bytes`` event into the
``usage_events`` stream. No-op when
``settings.metering_enabled=false`` so operators can leave the
task enabled without recording rows until metering read paths
are wired up.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.modules.metering.storage_sampler import sample_storage_bytes

logger = logging.getLogger(__name__)


def run_scheduled_storage_metering(session: Session) -> None:
    recorded = sample_storage_bytes(session)
    if recorded is not None:
        logger.info("Scheduled storage_bytes sample: %d bytes recorded", recorded)
