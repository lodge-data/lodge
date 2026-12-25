"""Resolve shared history once before reading a batch of complete card trends."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Sequence

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.projects.projects import Project
from backend.modules.ontology.insights.service import (
    BRIEF_SCORE_PROPERTY,
    TREND_DAYS,
    brief_score_trend,
)
from backend.modules.ontology.timeseries.resolution_sources import source_owners


def brief_score_trends_batch(
    session: Session,
    *,
    project: Project,
    entities: Sequence[Entity],
    now: datetime,
) -> dict[uuid.UUID, dict[str, Any]]:
    """Keep the canonical history reader; avoid resolving empty histories per card.

    Membership and observation presence come from the same source transaction
    as the rest of the card. Absence is checked across every canonical source,
    so an entity without its own observations can still inherit a merged history.
    """
    if not entities:
        return {}
    owners = source_owners(
        session,
        entity_ids=[entity.id for entity in entities],
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    recorded = session.exec(
        select(EntityTimeSeriesObservation.entity_id)
        .where(col(EntityTimeSeriesObservation.entity_id).in_(tuple(owners)))
        .where(col(EntityTimeSeriesObservation.project_id) == project.id)
        .where(col(EntityTimeSeriesObservation.tenant_id) == project.tenant_id)
        .where(col(EntityTimeSeriesObservation.property_name) == BRIEF_SCORE_PROPERTY)
        .distinct()
    ).all()
    observed_subjects = {subject for source in recorded for subject in owners[source]}
    return {
        entity.id: (
            brief_score_trend(
                session,
                entity=entity,
                now=now,
                owners={
                    source: targets for source, targets in owners.items() if entity.id in targets
                },
            )
            if entity.id in observed_subjects
            else {"property": BRIEF_SCORE_PROPERTY, "days": TREND_DAYS, "points": [], "delta": None}
        )
        for entity in entities
    }
