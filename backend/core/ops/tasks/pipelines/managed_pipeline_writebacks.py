"""Scheduled dispatch for approved managed-pipeline writeback effects."""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.managed_pipelines.runtime.writeback import dispatch_approved_effects
from backend.modules.webhooks import HttpxPoster

logger = logging.getLogger(__name__)


def run_scheduled_managed_pipeline_writebacks(session: Session) -> None:
    result = dispatch_approved_effects(session, webhook_poster=HttpxPoster())
    logger.info(
        "Scheduled managed-pipeline writebacks: considered=%d attempted=%d "
        "sent=%d failed=%d poisoned=%d",
        result.considered,
        result.attempted,
        result.sent,
        result.failed,
        result.poisoned,
    )
    if result.attempted:
        record_event(
            session=session,
            event_type="managed_pipeline.writebacks.scheduled",
            actor=None,
            actor_email="scheduler",
            details={
                "considered": result.considered,
                "attempted": result.attempted,
                "sent": result.sent,
                "failed": result.failed,
                "poisoned": result.poisoned,
            },
        )


__all__ = ["run_scheduled_managed_pipeline_writebacks"]
