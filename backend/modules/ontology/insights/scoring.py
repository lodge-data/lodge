"""Record every briefed entity's score as a timeline.

A type declares a brief on its ``summary_card`` (``{"brief": {"score_property":
"cii_score"}}``), which is what puts the brief on its card. The scorer reads
the same declaration and, on a schedule, computes the same score the card
shows and appends it as a direct ``brief_score`` observation. That gives the
brief its trend ("up 12 since Monday"), gives a map something to colour a
chokepoint by, and -- weeks from now -- gives a model a feature history with
timestamps, which is the thing a learned score cannot be trained without.

The scorer runs in a system worker scope, whose connection reads every record
by design: a score is a number about a neighbourhood, not a property of anyone
in it. The recorded observation inherits its entity's access requirements.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.insights.brief_read import compute_entity_brief
from backend.modules.ontology.insights.service import (
    BRIEF_SCORE_PROPERTY,
)
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)

logger = logging.getLogger(__name__)

#: Entities scored per type per pass. The World Monitor types that carry a
#: brief are tens to hundreds; a type with tens of thousands is scored a
#: slice at a time, oldest score first, and the schedule comes back.
DEFAULT_PASS_LIMIT = 1_000

#: Signals window the scorer uses, matching the card's default.
SCORER_SIGNAL_DAYS = 7


@dataclass(frozen=True)
class BriefedType:
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    entity_type: str
    score_property: Optional[str]


def brief_config(summary_card: Mapping[str, Any] | None) -> Optional[dict[str, Any]]:
    """The ``brief`` a type's summary card declares: ``{}`` for ``true``, the
    object as given, or ``None`` when the card asks for no brief. The same
    shapes the card parser accepts."""

    if not isinstance(summary_card, Mapping):
        return None
    raw = summary_card.get("brief")
    if raw is True:
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    return None


def briefed_types(session: Session, *, recording_only: bool = True) -> list[BriefedType]:
    """Declared briefs, optionally limited to types requesting score history."""

    stmt = (
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.deprecated_at).is_(None))
        .where(main_owned_clause(EntityTypeDefinition))
        .where(col(EntityTypeDefinition.summary_card).op("?")("brief"))
        .order_by(col(EntityTypeDefinition.project_id), col(EntityTypeDefinition.name))
    )
    out: list[BriefedType] = []
    for row in session.scalars(stmt).all():
        config = brief_config(row.summary_card)
        if config is None:
            continue
        if recording_only and config.get("record_scores") is False:
            continue
        score_property = config.get("score_property")
        out.append(
            BriefedType(
                project_id=row.project_id,
                tenant_id=row.tenant_id,
                entity_type=row.name,
                score_property=str(score_property) if score_property else None,
            )
        )
    return out


def score_bucket(now: datetime) -> str:
    """One score per entity per hour: re-running inside the hour replays."""

    return now.strftime("%Y-%m-%dT%H")


def bucket_start(now: datetime) -> datetime:
    """The observation's instant: the hour, not the minute the scorer ran, so
    a replay inside the hour presents the same observation."""

    return now.replace(minute=0, second=0, microsecond=0)


def record_brief_scores(
    session: Session,
    *,
    briefed: BriefedType,
    now: datetime,
    limit: int = DEFAULT_PASS_LIMIT,
) -> dict[str, Any]:
    """Score up to ``limit`` entities of one briefed type and append each score
    as a ``brief_score`` observation. Entities the brief finds nothing to
    score (``score`` is null) get no observation: an absence recorded as a
    zero would draw a calm line for an unobserved place."""

    project = session.get(Project, briefed.project_id)
    if project is None:
        return {"entity_type": briefed.entity_type, "skipped": "project missing"}
    # Least recently scored first, never-scored before all. A pass bounded to
    # ``limit`` then ROTATES through a type larger than the limit instead of
    # re-scoring the same newest thousand every hour while the rest never get
    # a reading.
    last_scored = (
        select(
            col(EntityTimeSeriesObservation.entity_id).label("entity_id"),
            func.max(col(EntityTimeSeriesObservation.observed_at)).label("scored_at"),
        )
        .where(col(EntityTimeSeriesObservation.property_name) == BRIEF_SCORE_PROPERTY)
        .group_by(col(EntityTimeSeriesObservation.entity_id))
        .subquery("last_scored")
    )
    stmt = (
        select(Entity)
        .outerjoin(last_scored, last_scored.c.entity_id == col(Entity.id))
        .where(col(Entity.project_id) == briefed.project_id)
        .where(col(Entity.entity_type) == briefed.entity_type)
        .where(col(Entity.archived_at).is_(None))
        .where(branch_scope_clause(Entity))
        .order_by(last_scored.c.scored_at.asc().nulls_first(), col(Entity.id))
        .limit(max(1, limit))
    )
    if briefed.tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == briefed.tenant_id)
    scored = unscored = replayed = 0
    bucket = score_bucket(now)
    cache: dict[tuple[uuid.UUID, str], str] = {}
    for entity in session.scalars(stmt).all():
        brief = compute_entity_brief(
            session,
            entity=entity,
            project=project,
            score_property=briefed.score_property,
            signal_days=SCORER_SIGNAL_DAYS,
            now=now,
            score_only=True,
        )
        score = brief.get("score")
        if not score:
            unscored += 1
            continue
        parts = ", ".join(
            f"{part['key']} +{part['contribution']}" for part in score.get("components", [])
        )
        try:
            _, created = insert_entity_timeseries_observation(
                session,
                entity=entity,
                property_name=BRIEF_SCORE_PROPERTY,
                observed_at=bucket_start(now),
                value=float(score["value"]),
                value_type="number",
                evidence=f"brief score {score['value']} ({score['band']}): {parts}",
                actor_id=None,
                source_locator={"kind": "entity_brief", "bucket": bucket},
                idempotency_key=f"{BRIEF_SCORE_PROPERTY}:{entity.id}:{bucket}",
                value_type_cache=cache,
            )
        except ValueError as exc:
            # The hour already has a score and the world moved inside it. The
            # first reading of the hour stands; the next hour records the move.
            if "idempotency_key" not in str(exc):
                raise
            created = False
        if created:
            scored += 1
        else:
            replayed += 1
    return {
        "project_id": str(briefed.project_id),
        "entity_type": briefed.entity_type,
        "scored": scored,
        "unscored": unscored,
        "replayed": replayed,
    }
