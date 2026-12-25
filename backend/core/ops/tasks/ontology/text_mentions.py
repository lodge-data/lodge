"""Scheduled text-mention linking: every project with an enabled
``text_mention`` relationship type gets one bounded pass over its newest
sources. The lookback overlaps the cadence generously, and an edge that
exists is skipped, so a missed tick costs nothing and a double tick writes
nothing twice."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.config import settings
from backend.modules.ontology.mentions.text_mention import (
    link_project_text_mentions,
    text_mention_projects,
)

logger = logging.getLogger(__name__)


def run_scheduled_text_mention_linking(session: Session) -> None:
    since = datetime.now(timezone.utc) - timedelta(
        hours=settings.scheduled_text_mention_lookback_hours
    )
    for project_id, tenant_id in text_mention_projects(session):
        try:
            summaries = link_project_text_mentions(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                since=since,
                limit=settings.scheduled_text_mention_pass_limit,
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("text-mention linking failed for project %s", project_id)
            continue
        for summary in summaries:
            if summary.edges_created:
                logger.info("text-mention linking %s", summary.as_dict())
