"""Scheduled brief scoring: every type whose summary card declares a brief
gets its entities' scores appended as ``brief_score`` observations, one per
entity per hour bucket, so the card's trend and a future model both have a
history to read."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlmodel import Session

from backend.config import settings
from backend.modules.ontology.insights.scoring import briefed_types, record_brief_scores

logger = logging.getLogger(__name__)


def run_scheduled_brief_scoring(session: Session) -> None:
    now = datetime.now(timezone.utc)
    for briefed in briefed_types(session):
        try:
            summary = record_brief_scores(
                session,
                briefed=briefed,
                now=now,
                limit=settings.scheduled_brief_scoring_pass_limit,
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "brief scoring failed for %s/%s", briefed.project_id, briefed.entity_type
            )
            continue
        if summary.get("scored"):
            logger.info("brief scoring %s", summary)
