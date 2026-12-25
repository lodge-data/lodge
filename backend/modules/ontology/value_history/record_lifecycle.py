"""When records were removed and restored, and by whom.

Removing a record archives it and restoring it clears the archive, so the row
keeps only its latest state. Each removal and restore also emits a domain
event naming the record and the person, which is what this module reads: the
full sequence of times a record left and came back.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlmodel import Session, col, select

from backend.models.events.domain_events import DomainEvent
from backend.modules.assets import AssetKind
from backend.modules.ontology.value_history.branch_lineage import Lineage, inherited, unhooked
from backend.modules.ontology.value_history.causes import at

ARCHIVE = "asset.archive"
RESTORE = "asset.restore"
_CHUNK = 5000


@dataclass(frozen=True)
class LifecycleEvent:
    at: datetime
    removed: bool
    actor_id: uuid.UUID | None


def lifecycle_events(
    session: Session,
    project_id: uuid.UUID,
    ids: Iterable[uuid.UUID],
    record: Lineage | None = None,
) -> dict[uuid.UUID, list[LifecycleEvent]]:
    """Each record's removals and restores, oldest first, keyed by the id they name."""

    wanted = list(dict.fromkeys(ids))
    found: dict[uuid.UUID, list[LifecycleEvent]] = {}
    for start in range(0, len(wanted), _CHUNK):
        chunk = wanted[start : start + _CHUNK]
        rows = session.exec(
            unhooked(
                select(DomainEvent)
                .where(
                    col(DomainEvent.project_id) == project_id,
                    col(DomainEvent.verb).in_([ARCHIVE, RESTORE]),
                    col(DomainEvent.asset_kind) == AssetKind.ENTITY.value,
                    col(DomainEvent.asset_id).in_(chunk),
                    inherited(
                        DomainEvent,
                        record_column=DomainEvent.asset_id,
                        time_column=DomainEvent.emitted_at,
                        record=record,
                    ),
                )
                .order_by(col(DomainEvent.emitted_at), col(DomainEvent.id))
            )
        ).all()
        for row in rows:
            if row.asset_id is None:
                continue
            found.setdefault(row.asset_id, []).append(
                LifecycleEvent(
                    at=at(row.emitted_at), removed=row.verb == ARCHIVE, actor_id=row.actor_id
                )
            )
    return found


__all__ = ["ARCHIVE", "RESTORE", "LifecycleEvent", "lifecycle_events"]
