"""Scheduled sweep of dirty property-facet cache rows.

A project's cache is normally kept current by two mechanisms: write-path
triggers that dirty-mark the rows a write could have invalidated (a Main
property-index run completes; a merge lands; the single-target
``property_values.service`` sync functions; the read-time policy
-fingerprint guard -- see ``facet_summary.py``'s module docstring for the
full writer list), and the staleness backstop below for writers that do
not. This sweep is the backstop for BOTH: a dispatch that never arrived
(broker hiccup), a refresh interrupted before it finished, a merge's
dirty-marking with no immediately following refresh, or a row nothing ever
explicitly dirty-marked, all leave (or become) a row this sweep picks up.

Bounded and fast by construction: the scheduler runs every periodic task
in one tick on one session, so this handler only queries which projects are
dirty and dispatches one message per project. The actual refresh work
happens in the dispatched actor, off this session and off this tick.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import literal_column, or_
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_property_facet_summary import (
    FACET_ALGORITHM_VERSION,
    POLICY_SCOPE_SENSITIVE,
    OntologyPropertyFacetSummary,
)

logger = logging.getLogger(__name__)

#: One project's dirty row is enough to queue it; cap how many projects one
#: tick dispatches so a large dirty backlog cannot flood the queue at once.
_MAX_PROJECTS_PER_TICK = 200


def dirty_project_ids(session: Session, *, limit: int = _MAX_PROJECTS_PER_TICK) -> list[uuid.UUID]:
    """Projects with dirty rows in the scope the refresh actor still builds."""

    from sqlalchemy import func

    stmt = (
        select(OntologyPropertyFacetSummary.project_id)
        .where(
            or_(
                col(OntologyPropertyFacetSummary.dirty).is_(True),
                col(OntologyPropertyFacetSummary.algorithm_version)
                < literal_column(str(FACET_ALGORITHM_VERSION)),
            ),
            col(OntologyPropertyFacetSummary.policy_scope) == POLICY_SCOPE_SENSITIVE,
        )
        .group_by(col(OntologyPropertyFacetSummary.project_id))
        .order_by(func.count().desc())
        .limit(limit)
    )
    return [row for row in session.exec(stmt).all() if row is not None]


def run_scheduled_property_facet_summary_sweep(session: Session) -> None:
    from backend.modules.ontology.property_values.facet_summary import mark_stale_rows_dirty
    from backend.workers.property_facet_summary import dispatch_property_facet_summary_refresh

    # The staleness backstop first: a writer that never hooks the cache
    # directly (a batch resync, or one this module's writer list missed)
    # otherwise leaves its row stale forever, since nothing else notices.
    # Marking it dirty here folds it into the same dispatch below -- no
    # separate pass, no separate dispatch.
    staled = mark_stale_rows_dirty(session)
    if staled:
        session.commit()
        logger.info("property facet summary sweep: staleness backstop marked %d row(s)", staled)

    project_ids = dirty_project_ids(session)
    for project_id in project_ids:
        dispatch_property_facet_summary_refresh(project_id=project_id)
    if project_ids:
        logger.info("property facet summary sweep: dispatched %d project(s)", len(project_ids))


__all__ = ["dirty_project_ids", "run_scheduled_property_facet_summary_sweep"]
