"""Scheduled tick that correlates inbound email threads to the sends they answer."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.communications.reply_correlation import (
    correlate_replies_for_project,
)

logger = logging.getLogger(__name__)


def run_scheduled_reply_correlation(session: Session) -> None:
    """Sweep every project that could possibly have a reply to correlate."""
    totals = {"projects": 0, "correlated": 0, "tracked": 0, "stale": 0}
    # Explicitly Main-scoped. Branch scope is ambient, and the admin
    # run-now route enqueues with whatever branch the caller had selected,
    # so without this a manual trigger would sweep every project under one
    # project's branch.
    with selected_branch_scope(None):
        for project_id in _projects_with_gmail(session):
            try:
                counts = correlate_replies_for_project(session, project_id=project_id)
                # Commit only when something was written. A deployment with many
                # projects would otherwise issue one empty commit per project per
                # tick, forever, to record nothing.
                if counts["correlated"]:
                    session.commit()
            except Exception:
                # One project's malformed thread id must not stop every other
                # project's lifecycle. The next tick retries; the write is
                # idempotent on the thread's own touch timestamp.
                session.rollback()
                logger.exception("reply correlation failed for project %s", project_id)
                continue
            totals["projects"] += 1
            for key in ("correlated", "tracked", "stale"):
                totals[key] += counts.get(key, 0)
    if totals["correlated"] or totals["stale"]:
        logger.info(
            "Reply correlation: projects=%d correlated=%d tracked=%d stale=%d",
            totals["projects"],
            totals["correlated"],
            totals["tracked"],
            totals["stale"],
        )


def _projects_with_gmail(session: Session) -> list[uuid.UUID]:
    """Only projects with a Gmail connector can have a thread to join.

    Selecting these rather than every project keeps the correlation scan off
    the great majority of projects, which have no Gmail connector at all and
    would otherwise pay for that discovery every five minutes.
    """
    return list(
        session.exec(
            select(ConnectorConfig.project_id)
            .where(col(ConnectorConfig.connector_type) == "gmail")
            .distinct()
        ).all()
    )


__all__ = ["run_scheduled_reply_correlation"]
