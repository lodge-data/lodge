"""Periodic fallback for interrupted materialization scratch cleanup."""

from __future__ import annotations

import logging

from sqlmodel import Session, col, select

from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import (
    PROPERTY_INDEX_RUN_STATUSES,
    TabularOntologyPropertyIndexRun,
)
from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
    delete_terminal_scratch_batch,
    reclaim_empty_scratch_storage,
)

logger = logging.getLogger(__name__)


def run_scheduled_materialization_scratch_reclamation(session: Session) -> int:
    """Reclaim one bounded page per table without delaying run terminalization.

    Worker-side cleanup at run end is the primary path. While a worker owns a
    run, the six candidate scans compete with it for the same disk IOPS and
    cannot reclaim that run's scratch anyway, so the tick waits out active
    runs and their property-index children; the backlog then drains at one page
    per table per minute.
    """

    active = session.exec(
        select(TabularOntologyMaterializationRun.id)
        .where(
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.claimed)
        )
        .limit(1)
        .execution_options(include_all_project_branches=True)
    ).first()
    if active is not None:
        logger.debug("materialization scratch reclamation deferred; run %s is active", active)
        return 0
    active_index = session.exec(
        select(TabularOntologyPropertyIndexRun.id)
        .where(col(TabularOntologyPropertyIndexRun.status).in_(PROPERTY_INDEX_RUN_STATUSES.claimed))
        .limit(1)
        .execution_options(include_all_project_branches=True)
    ).first()
    if active_index is not None:
        logger.debug(
            "materialization scratch reclamation deferred; index %s is active", active_index
        )
        return 0
    deleted = delete_terminal_scratch_batch(session)
    reclaim_empty_scratch_storage(session)
    return deleted


__all__ = ["run_scheduled_materialization_scratch_reclamation"]
