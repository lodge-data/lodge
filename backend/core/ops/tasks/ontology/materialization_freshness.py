"""Scheduled refresh of stale tabular materializations.

A DataTable that syncs every hour is only as useful as the materialization
that turns its rows into entities. The asset-graph sensors trigger some
mappings on new transactions; the rest would go stale silently, with a
DataTable holding transactions newer than its mapping's last run.

The freshness module already knows how to find and queue them, in
dependency order, one durable run each. This task walks every project with
active mappings and hands it a bounded slice per tick.
"""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    refresh_stale_tabular_materializations,
)

logger = logging.getLogger(__name__)


def projects_with_active_mappings(session: Session) -> list[uuid.UUID]:
    """Every project that has at least one active mapping on its main branch."""

    stmt = (
        select(TabularOntologyMapping.project_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(main_owned_clause(TabularOntologyMapping))
        .distinct()
    )
    return [row for row in session.exec(stmt).all() if row is not None]


def run_scheduled_materialization_freshness(session: Session) -> None:
    for project_id in projects_with_active_mappings(session):
        project = session.get(Project, project_id)
        if project is None:
            continue
        try:
            result = refresh_stale_tabular_materializations(
                session,
                project=project,
                actor_id=None,
                max_details=20,
                max_mappings=settings.scheduled_materialization_freshness_max_mappings,
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("materialization freshness refresh failed for project %s", project_id)
            continue
        queued = int(result.get("queued_mappings") or 0)
        if queued:
            logger.info(
                "materialization freshness: project %s queued %d stale mapping(s) (%s)",
                project_id,
                queued,
                ", ".join(
                    str(row.get("mapping_name") or row.get("mapping_id"))
                    for row in (result.get("mappings") or [])[:8]
                ),
            )
