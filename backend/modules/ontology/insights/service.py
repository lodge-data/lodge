"""The entity brief, computed: what an entity touches, what is going on
around it, and a score made of named parts. The API route authenticates
and audits; the scheduled scorer records; both read through here so the
number on the card and the number in the history are the same number."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_types.time_binding import (
    TimeBinding,
    parse_instant,
)
from backend.modules.ontology.insights.entity_brief import (
    ACTIVE_OPEN_ENDED_DAYS,
    GLANCE_PROPERTY_LIMIT,
    Neighbour,
    score_band,
)
from backend.modules.ontology.insights.freshness import (
    ChangeHorizon,
    active_until_sql,
    aware,
    claimed_at_sql,
)
from backend.modules.ontology.insights.signal_candidates import SIGNAL_CANDIDATES
from backend.modules.ontology.record_rendering import render_entities
from backend.modules.ontology.timeseries.observations import list_direct_observation_points
from backend.modules.permissions.data_access.record_admission import hidden_ids

#: The direct-observation timeline the scheduled scorer writes and the brief
#: reads back as its trend. A property name rather than a table: it rides the
#: same time-series read every other timeline does.
BRIEF_SCORE_PROPERTY = "brief_score"
TREND_DAYS = 7

#: Relationships read for the brief. Enough that a chokepoint's every
#: commodity and a country's first few hundred assets are counted; bounded so
#: a hub with fifty thousand edges answers in the same time as anything else.
BRIEF_RELATIONSHIP_LIMIT = 200

#: Rows read per mention type: the newest few, for the group's members. The
#: signals query reads the rest.
MENTION_WINDOW_LIMIT = 6

#: Signals returned, and the candidates scanned before access screening.
SIGNAL_LIMIT = 6

MAX_SIGNAL_DAYS = 90


def screened_properties(
    session: Session,
    project_id: uuid.UUID,
    entities: Sequence[Entity],
) -> dict[uuid.UUID, dict[str, Any]]:
    """Each entity's properties as this reader may see them, in one batch.

    The entities were read on the reader's connection, so row-level security
    already withheld what it may not read. This rejoins the protected values it
    may read and, for a public read, drops records and fields not released for
    embedding. An entity missing from the result is withheld as a whole.
    """

    unique = list({entity.id: entity for entity in entities}.values())
    return {
        uuid.UUID(str(row["id"])): row.get("properties") or {}
        for row in render_entities(session, project_id, unique)
    }


def _linked_signal_candidates(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    mention_types: list[str],
    since: datetime,
) -> tuple[list[tuple[Entity, str]], int, Optional[datetime]]:
    """Entities linked to this one by a text-mention edge inside the window,
    newest first, how many there are in all, and the oldest instant counted
    (the first to leave the window). These are the graph's own answer to
    "what names it", so when a project has declared mention types the brief
    reads them instead of scanning names itself."""

    if not mention_types:
        return [], 0, None
    claimed_at = func.coalesce(Entity.valid_from, Entity.updated_at)
    base = (
        select(Entity, EntityRelationship.properties)
        .join(EntityRelationship, col(EntityRelationship.from_entity_id) == col(Entity.id))
        .where(col(EntityRelationship.project_id) == project_id)
        .where(col(EntityRelationship.to_entity_id) == entity_id)
        .where(col(EntityRelationship.relationship_type).in_(mention_types))
        .where(col(Entity.archived_at).is_(None))
        .where(claimed_at >= since)
    )
    counted = base.order_by(None).add_columns(claimed_at.label("claimed_at")).subquery()
    total, oldest = session.execute(
        select(func.count(), func.min(counted.c.claimed_at)).select_from(counted)
    ).one()
    rows = session.execute(base.order_by(claimed_at.desc()).limit(SIGNAL_CANDIDATES)).all()
    out: list[tuple[Entity, str]] = []
    for entity, properties in rows:
        matched = (properties or {}).get("match") if isinstance(properties, dict) else None
        out.append((entity, str(matched) if matched else entity.canonical_name))
    return out, int(total), oldest


def _signal_instant(
    properties: Optional[dict[str, Any]], binding: Optional[TimeBinding], fallback: datetime
) -> datetime:
    if properties and binding and binding.valid_from_property:
        instant = parse_instant(properties.get(binding.valid_from_property))
        if instant is not None:
            return instant
    return fallback if fallback.tzinfo else fallback.replace(tzinfo=timezone.utc)


def brief_score_trend(
    session: Session,
    *,
    entity: Entity,
    now: datetime,
    owners: Mapping[uuid.UUID, set[uuid.UUID]] | None = None,
) -> dict[str, Any]:
    """The last week of recorded ``brief_score``, one point per day, and the
    change across it. Empty until the scheduled scorer has run twice."""

    points = [
        {"at": row["timestamp"].isoformat(), "value": float(row["value"])}
        for row in list_direct_observation_points(
            session,
            entity_id=entity.id,
            tenant_id=entity.tenant_id,
            property_name=BRIEF_SCORE_PROPERTY,
            start=now - timedelta(days=TREND_DAYS),
            end=now,
            value_type="number",
            granularity="day",
            limit=TREND_DAYS + 1,
            owners=owners,
        )
        if row.get("value") is not None
    ]
    delta = round(points[-1]["value"] - points[0]["value"], 1) if len(points) >= 2 else None
    return {"property": BRIEF_SCORE_PROPERTY, "days": TREND_DAYS, "points": points, "delta": delta}


#: Neighbours whose surroundings are counted. The brief names at most a few
#: per group; counting the whole window would be work nobody reads.
SURROUNDINGS_NEIGHBOUR_LIMIT = 48


def neighbour_surroundings(
    session: Session,
    neighbours: list[Neighbour],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    subject_id: uuid.UUID,
    timed_types: Sequence[str],
    mention_types: Sequence[str],
    since: datetime,
    now: datetime,
    changes: Optional[ChangeHorizon] = None,
) -> list[Neighbour]:
    """The neighbours with their second ring counted: timed entities active
    beside each (any relationship but a mention, the subject excluded) and
    coverage naming each inside the signal window. Two grouped queries over
    the neighbour ids; counts only, so nothing unscreened is named.
    ``changes`` receives the first instant a counted row leaves either set."""

    counted = neighbours[:SURROUNDINGS_NEIGHBOUR_LIMIT]
    ids = []
    for neighbour in counted:
        try:
            ids.append(uuid.UUID(neighbour.entity_id))
        except (TypeError, ValueError):
            continue
    if not ids:
        return neighbours
    active: dict[str, int] = {}
    if timed_types:
        rows = session.execute(
            text(
                f"""
                SELECT n.nid, count(DISTINCT t.id), min({active_until_sql("t")})
                FROM unnest(CAST(:ids AS uuid[])) AS n(nid)
                JOIN entity_relationships r
                  ON r.project_id = :project_id
                 AND (r.from_entity_id = n.nid OR r.to_entity_id = n.nid)
                 AND NOT (r.relationship_type = ANY(CAST(:mention_types AS text[])))
                JOIN entities t
                  ON t.id = CASE WHEN r.from_entity_id = n.nid
                            THEN r.to_entity_id ELSE r.from_entity_id END
                WHERE t.archived_at IS NULL
                  AND {main_owned_sql("t", table="entities")}
                  AND t.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND t.id <> :subject_id
                  AND t.entity_type = ANY(CAST(:timed_types AS text[]))
                  AND (t.valid_to > :now OR (t.valid_to IS NULL AND t.valid_from > :open_since))
                GROUP BY n.nid
                """
            ),
            {
                "ids": [str(value) for value in ids],
                "project_id": project_id,
                "tenant_id": tenant_id,
                "subject_id": subject_id,
                "timed_types": list(timed_types),
                "mention_types": list(mention_types) or [""],
                "now": now,
                "open_since": now - timedelta(days=ACTIVE_OPEN_ENDED_DAYS),
            },
        ).all()
        active = {str(row[0]): int(row[1]) for row in rows}
        if changes is not None:
            changes.note(*(row[2] for row in rows))
    mentions: dict[str, int] = {}
    if mention_types:
        rows = session.execute(
            text(
                f"""
                SELECT r.to_entity_id, count(*), min({claimed_at_sql("t")})
                FROM entity_relationships r
                JOIN entities t ON t.id = r.from_entity_id
                WHERE r.project_id = :project_id
                  AND r.relationship_type = ANY(CAST(:mention_types AS text[]))
                  AND r.to_entity_id = ANY(CAST(:ids AS uuid[]))
                  AND t.archived_at IS NULL
                  AND {main_owned_sql("t", table="entities")}
                  AND {claimed_at_sql("t")} >= :since
                GROUP BY r.to_entity_id
                """
            ),
            {
                "ids": [str(value) for value in ids],
                "project_id": project_id,
                "mention_types": list(mention_types),
                "since": since,
            },
        ).all()
        mentions = {str(row[0]): int(row[1]) for row in rows}
        if changes is not None:
            changes.note(*(row[2] + (now - since) for row in rows if row[2] is not None))
    if not active and not mentions:
        return neighbours
    return [
        replace(
            neighbour,
            active_count=active.get(neighbour.entity_id, 0),
            mention_count=mentions.get(neighbour.entity_id, 0),
        )
        for neighbour in neighbours
    ]


#: Rows a scores list returns at most. It is a watch list, not an export.
SCORES_LIMIT_MAX = 500


def recorded_scores(
    session: Session,
    *,
    project: Project,
    entity_type: Optional[str],
    now: datetime,
    limit: int,
) -> list[dict[str, Any]]:
    """Every entity with a recorded ``brief_score`` in the last week: its
    latest score and how far it moved across the window, biggest move first.

    This is the read behind a "what changed" list. It never recomputes a
    brief: it reads what the scheduled scorer wrote, so a hundred rows cost
    one query. Row-level security on the reader's connection withholds the
    observations and entities it may not read; a public read also drops
    records not released for embedding.
    """

    since = now - timedelta(days=TREND_DAYS)
    rows = session.execute(
        text(
            f"""
            WITH obs AS (
                SELECT o.entity_id, o.observed_at, (o.value::text)::float AS value
                FROM entity_timeseries_observations o
                JOIN entities e ON e.id = o.entity_id
                WHERE e.project_id = :project_id
                  AND e.archived_at IS NULL
                  AND {main_owned_sql("e", table="entities")}
                  AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
                  AND (:entity_type IS NULL OR e.entity_type = :entity_type)
                  AND o.property_name = :property_name
                  AND o.observed_at >= :since
                  AND o.value::text <> 'null'
            ),
            latest AS (
                SELECT DISTINCT ON (entity_id) entity_id, observed_at, value
                FROM obs ORDER BY entity_id, observed_at DESC
            ),
            earliest AS (
                SELECT DISTINCT ON (entity_id) entity_id, observed_at, value
                FROM obs ORDER BY entity_id, observed_at ASC
            )
            SELECT latest.entity_id, latest.value, latest.observed_at,
                   CASE WHEN earliest.observed_at < latest.observed_at
                        THEN latest.value - earliest.value END AS delta
            FROM latest JOIN earliest USING (entity_id)
            ORDER BY abs(coalesce(latest.value - earliest.value, 0)) DESC, latest.value DESC
            LIMIT :limit
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "entity_type": entity_type,
            "property_name": BRIEF_SCORE_PROPERTY,
            "since": since,
            "limit": max(1, min(limit, SCORES_LIMIT_MAX)) * 2,
        },
    ).all()
    if not rows:
        return []
    entity_ids = [row[0] for row in rows]
    # One reading per day per entity for the window, so a list row can draw
    # the week's shape beside its number. One grouped query for the whole
    # page, not one per row.
    daily = session.execute(
        text(
            """
            SELECT o.entity_id, date_trunc('day', o.observed_at) AS day, avg((o.value::text)::float)
            FROM entity_timeseries_observations o
            WHERE o.entity_id = ANY(CAST(:entity_ids AS uuid[]))
              AND o.property_name = :property_name
              AND o.observed_at >= :since
              AND o.value::text <> 'null'
            GROUP BY o.entity_id, day
            ORDER BY o.entity_id, day
            """
        ),
        {"entity_ids": entity_ids, "property_name": BRIEF_SCORE_PROPERTY, "since": since},
    ).all()
    points_by_entity: dict[uuid.UUID, list[float]] = {}
    for entity_id, _day, value in daily:
        points_by_entity.setdefault(entity_id, []).append(round(float(value), 1))
    denied = hidden_ids(session, project.id, AssetKind.ENTITY, entity_ids)
    entities = {
        row.id: row for row in session.exec(select(Entity).where(col(Entity.id).in_(entity_ids)))
    }
    out: list[dict[str, Any]] = []
    for entity_id, value, observed_at, delta in rows:
        entity = entities.get(entity_id)
        if entity is None or entity_id in denied:
            continue
        score = float(value)
        out.append(
            {
                "id": str(entity_id),
                "name": entity.canonical_name,
                "entity_type": entity.entity_type,
                "score": round(score, 1),
                "band": score_band(score),
                "recorded_at": aware(observed_at).isoformat(),
                "delta": round(float(delta), 1) if delta is not None else None,
                "days": TREND_DAYS,
                "points": points_by_entity.get(entity_id, []),
            }
        )
        if len(out) >= limit:
            break
    return out


def parse_glance_properties(raw: Optional[str]) -> list[str]:
    """A comma-separated list of property names, trimmed, de-duplicated,
    capped at ``GLANCE_PROPERTY_LIMIT``; junk is dropped, never an error."""

    if not raw:
        return []
    seen: dict[str, None] = {}
    for part in raw.split(","):
        name = part.strip()
        if name and len(name) <= 128 and name not in seen:
            seen[name] = None
        if len(seen) >= GLANCE_PROPERTY_LIMIT:
            break
    return list(seen)
