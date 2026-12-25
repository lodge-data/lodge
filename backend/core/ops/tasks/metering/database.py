"""Scheduled PostgreSQL storage gauge sampler."""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.modules.metering.database_sampler import sample_database_bytes

logger = logging.getLogger(__name__)


def run_scheduled_database_metering(session: Session) -> None:
    sample = sample_database_bytes(session)
    if sample is not None:
        logger.info(
            "Scheduled database_bytes sample: deployment=%d attributed=%d tenants=%d",
            sample.deployment_bytes,
            sample.attributed_bytes,
            len(sample.tenant_bytes),
        )
