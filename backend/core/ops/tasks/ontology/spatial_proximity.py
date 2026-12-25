"""Scheduled spatial-proximity linking: every project with an enabled
``spatial_proximity`` relationship type gets one bounded pass over its
newest sources. The lookback overlaps the cadence generously, and an edge
that exists is skipped, so a missed tick costs nothing and a double tick
writes nothing twice."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.config import settings
from backend.modules.ontology.proximity.spatial_proximity import (
    link_project_spatial_proximity,
    spatial_proximity_projects,
)

logger = logging.getLogger(__name__)


def run_scheduled_spatial_proximity_linking(session: Session) -> None:
    since = datetime.now(timezone.utc) - timedelta(
        hours=settings.scheduled_spatial_proximity_lookback_hours
    )
    for project_id, tenant_id in spatial_proximity_projects(session):
        try:
            summaries = link_project_spatial_proximity(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                since=since,
                limit=settings.scheduled_spatial_proximity_pass_limit,
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("spatial-proximity linking failed for project %s", project_id)
            continue
        for summary in summaries:
            if summary.edges_created or summary.details.get("unavailable"):
                logger.info("spatial-proximity linking %s", summary.as_dict())


__all__ = ["run_scheduled_spatial_proximity_linking"]
