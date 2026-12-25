"""Which records of some types existed when: the population a set history counts.

Every record of the counted types in the selected scope, archived ones
included, with each time it entered and left: created, removed, restored and
archived. A branch's working copy is dated by the Main record it was forked
from and carries that record's removals and restores, so a fork is not a change.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.value_history.branch_lineage import fork_origins, unhooked
from backend.modules.ontology.value_history.causes import at, utc
from backend.modules.ontology.value_history.record_lifecycle import (
    LifecycleEvent,
    lifecycle_events,
)

#: Records of the counted types reconstructed in one read. A larger set is
#: refused whole with its size rather than reconstructed in part.
MAX_POPULATION = 50_000
CHUNK = 5000


class PopulationTooLarge(ValueError):
    def __init__(self, count: int):
        super().__init__(
            f"These records' types hold {count:,} records; history is reconstructed for "
            f"at most {MAX_POPULATION:,}."
        )
        self.count = count


@dataclass(frozen=True)
class Row:
    id: uuid.UUID
    entity_type: str
    created_at: datetime
    archived_at: datetime | None
    mapping_id: uuid.UUID | None
    source_kind: str | None
    source_id: uuid.UUID | None
    archived_reason: str | None
    #: The Main record a branch working copy was forked from, and when.
    origin: uuid.UUID | None = None
    forked_at: datetime | None = None


@dataclass(frozen=True)
class Move:
    """One record entering or leaving the set: when, and the removal or restore event."""

    at: datetime
    entering: bool
    event: LifecycleEvent | None = None


def population(session: Session, project_id: uuid.UUID, types: set[str]) -> list[Row]:
    """Every record of ``types`` in the selected scope, archived ones included.

    A branch's working copy is dated by the Main record it was forked from, and
    carries that record's removals and restores, so a fork is not an entry.
    """

    where = and_(
        col(Entity.project_id) == project_id,
        col(Entity.entity_type).in_(types),
        branch_scope_clause(Entity),
    )
    total = session.exec(unhooked(select(func.count()).select_from(Entity).where(where))).one()
    if total > MAX_POPULATION:
        raise PopulationTooLarge(total)
    rows = session.execute(
        unhooked(
            sa_select(
                col(Entity.id),
                col(Entity.entity_type),
                col(Entity.created_at),
                col(Entity.archived_at),
                col(Entity.source_mapping_id),
                col(Entity.source_asset_kind),
                col(Entity.source_asset_id),
                col(Entity.archived_reason),
            ).where(where)
        )
    ).all()
    forks = fork_origins(session, "entity", project_id, [row[0] for row in rows])
    began = _created_at(session, [origin for origin, _when in forks.values()])
    return [
        Row(
            id=row[0],
            entity_type=row[1],
            created_at=began.get(forks[row[0]][0], at(row[2])) if row[0] in forks else at(row[2]),
            archived_at=utc(row[3]),
            mapping_id=row[4],
            source_kind=row[5],
            source_id=row[6],
            archived_reason=row[7],
            origin=forks[row[0]][0] if row[0] in forks else None,
            forked_at=forks[row[0]][1] if row[0] in forks else None,
        )
        for row in rows
    ]


def _created_at(session: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime]:
    """When Main's records ``ids`` were created."""

    found: dict[uuid.UUID, datetime] = {}
    for start in range(0, len(ids), CHUNK):
        chunk = ids[start : start + CHUNK]
        for row in session.exec(
            unhooked(
                select(col(Entity.id), col(Entity.created_at)).where(
                    col(Entity.id).in_(chunk), main_owned_clause(Entity)
                )
            )
        ).all():
            found[row[0]] = at(row[1])
    return found


def lifecycles(
    session: Session, project_id: uuid.UUID, rows: list[Row]
) -> dict[uuid.UUID, list[LifecycleEvent]]:
    """Each record's removals and restores; a working copy's include Main's before the fork."""

    found = lifecycle_events(
        session, project_id, [row.id for row in rows] + [row.origin for row in rows if row.origin]
    )
    merged: dict[uuid.UUID, list[LifecycleEvent]] = {}
    for row in rows:
        inherited_events = [
            event
            for event in (found.get(row.origin, []) if row.origin else [])
            if row.forked_at is None or event.at <= row.forked_at
        ]
        events = inherited_events + found.get(row.id, [])
        if events:
            merged[row.id] = sorted(events, key=lambda event: event.at)
    return merged


def moves(row: Row, events: list[LifecycleEvent]) -> list[Move]:
    """When the record entered and left, ending in the state its row holds now.

    A removal or restore with no event (a merge, a run, an older write) is
    placed at the row's archive time.
    """

    moves = [Move(row.created_at, entering=True)]
    present = True
    for event in events:
        if event.at < row.created_at or event.removed != present:
            continue  # a repeat, or before the record existed: no change
        moves.append(Move(event.at, entering=not event.removed, event=event))
        present = not event.removed
    if row.archived_at is not None and present:
        moves.append(Move(max(row.archived_at, moves[-1].at), entering=False))
    elif row.archived_at is None and not present:
        # Restored with no event: it is here now, back from its last removal.
        moves.append(Move(moves[-1].at, entering=True))
    return moves


__all__ = [
    "CHUNK",
    "MAX_POPULATION",
    "Move",
    "PopulationTooLarge",
    "Row",
    "lifecycles",
    "moves",
    "population",
]
