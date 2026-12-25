"""What was in frame together, and when.

Deliberately outside resolution. Identity that rests on an object's neighbours
is circular: if two things merge partly because they co-occur, and co-occurrence
is computed from merged entities, one bad merge stops being contained and
propagates through the graph instead. So nothing here is ever read by the
resolver. It is a separate layer answering a separate question -- "what was
next to the bottle at 9:15pm" -- and if it is noisy, the noise stays in the
relationship layer rather than being laundered into identity.

Opt-in per observer, because co-visibility is only meaningful for a device
positioned so that being in frame together means something. A camera pointed
down a corridor sees everyone with everyone.

Edges carry valid-time bounded by the contiguous window both objects were
actually in frame. An edge is closed when either leaves and a new one opens if
they reappear, which produces more, shorter edges than one per session -- and
is the version that does not assert a relationship existed during a gap when
nothing was looking.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlmodel import Session, col, select

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.ontology.hive.observations import HIVE_OBJECT_TYPE, HIVE_SOURCE
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.relationship_types.crud import create_relationship_type

SEEN_WITH = "seen_with"


@dataclass(frozen=True)
class CoVisibilityWindow:
    """One contiguous stretch of two objects being in frame together."""

    observer: str
    entity_key_a: str
    entity_key_b: str
    first_seen: datetime
    last_seen: datetime


def track_covisibility(
    open_windows: dict[tuple[str, str, str], list[datetime]],
    closed_windows: list[CoVisibilityWindow],
    observer: str,
    present: list[tuple[str, datetime]],
) -> None:
    """Open, extend and close the windows two objects share in one frame."""

    keys = sorted({key for key, _ in present})
    now = max((at for _, at in present), default=None)
    live: set[tuple[str, str, str]] = set()
    for index, left in enumerate(keys):
        for right in keys[index + 1 :]:
            window_key = (observer, left, right)
            live.add(window_key)
            if window_key in open_windows:
                open_windows[window_key][1] = now or open_windows[window_key][1]
            elif now is not None:
                open_windows[window_key] = [now, now]
    for window_key in [key for key in open_windows if key[0] == observer and key not in live]:
        first_seen, last_seen = open_windows.pop(window_key)
        closed_windows.append(
            CoVisibilityWindow(
                observer=window_key[0],
                entity_key_a=window_key[1],
                entity_key_b=window_key[2],
                first_seen=first_seen,
                last_seen=last_seen,
            )
        )


def ensure_seen_with_type(
    session: Session, *, project: Project, actor_id: uuid.UUID | None = None
) -> RelationshipTypeDefinition:
    """Register the type through the normal registry, not as a bare string."""

    existing = session.exec(
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .where(col(RelationshipTypeDefinition.name) == SEEN_WITH)
    ).first()
    if existing is not None:
        return existing
    return create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=SEEN_WITH,
        display_name="Seen with",
        from_entity_type=HIVE_OBJECT_TYPE,
        to_entity_type=HIVE_OBJECT_TYPE,
        cardinality=CARDINALITY_MANY_TO_MANY,
        description=(
            "Both objects were in one sensor's frame over the same interval. "
            "Evidence of proximity in view, not of any relationship between "
            "the things themselves, and never an input to identity."
        ),
        created_by=actor_id,
    )


def record_covisibility(
    session: Session,
    *,
    project_id: uuid.UUID,
    windows: list[CoVisibilityWindow],
    actor_id: uuid.UUID | None = None,
) -> dict[str, int]:
    """Write closed co-visibility windows as valid-timed edges."""

    if not windows:
        return {"written": 0, "skipped": 0}
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    ensure_seen_with_type(session, project=project, actor_id=actor_id)
    source_datatable_id = _source_table_id(session, project_id=project_id, source=HIVE_SOURCE)
    run, envelope = start_projection_run(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=source_datatable_id,
        trigger_kind="hive_covisibility",
        projector_id="hive.covisibility.v1",
        write_scope=f"hive:{project.id}:covisibility",
        actor_id=actor_id,
        confidence=1.0,
    )

    entities = _entities_by_key(session, project_id=project_id)
    written = skipped = 0
    for window in windows:
        left = entities.get(window.entity_key_a)
        right = entities.get(window.entity_key_b)
        if left is None or right is None:
            # The objects exist as observations but have not materialized yet.
            # Skipping is correct: inventing an entity to hang an edge from
            # would create a second identity for a thing that already has one.
            skipped += 1
            continue
        # Undirected in meaning, stored once in a stable order, so A-with-B and
        # B-with-A do not become two edges describing one fact.
        first, second = sorted((left, right), key=lambda entity: str(entity.id))
        create_relationship(
            session,
            project_id,
            first.id,
            second.id,
            SEEN_WITH,
            properties={"observer": window.observer, "source": "hive:co-visibility"},
            projection_envelope=envelope,
            valid_from=window.first_seen,
            valid_to=window.last_seen,
            distinct_valid_from=True,
        )
        written += 1
    complete_projection_run(
        session,
        run,
        metadata={"written": written, "skipped": skipped},
    )
    return {"written": written, "skipped": skipped}


def _entities_by_key(session: Session, *, project_id: uuid.UUID) -> dict[str, Entity]:
    rows = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == HIVE_OBJECT_TYPE)
        .where(col(Entity.archived_at).is_(None))
    ).all()
    indexed: dict[str, Entity] = {}
    for entity in rows:
        identity = ((entity.properties or {}).get("_tabular") or {}).get("identity") or {}
        key = identity.get("entity_key")
        if key:
            indexed[str(key)] = entity
    return indexed


def _source_table_id(session: Session, *, project_id: uuid.UUID, source: str) -> uuid.UUID:
    table_id = session.exec(
        select(DataTable.id)
        .where(col(DataTable.project_id) == project_id)
        .where(col(DataTable.source_path) == source)
        .where(col(DataTable.archived_at).is_(None))
    ).first()
    if table_id is None:
        raise RuntimeError(f"Hive source table {source!r} does not exist")
    return table_id


__all__ = [
    "SEEN_WITH",
    "CoVisibilityWindow",
    "ensure_seen_with_type",
    "record_covisibility",
    "track_covisibility",
]
