"""Durable, content-free invalidations for the operational map."""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.events.operational_map_events import OperationalMapEvent

OPERATIONAL_MAP_EVENT_BATCH = 200


@dataclass(frozen=True)
class OperationalMapCursor:
    sequence: int

    def encode(self) -> str:
        raw = json.dumps({"s": self.sequence}, separators=(",", ":")).encode(
            "utf-8"
        )
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, raw: str) -> "OperationalMapCursor":
        try:
            padded = raw + "=" * (-len(raw) % 4)
            value = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
            sequence = value["s"]
            if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
                raise ValueError("cursor sequence must be a non-negative integer")
            return cls(sequence=sequence)
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError("invalid operational-map cursor") from exc


@dataclass(frozen=True)
class OperationalMapInvalidation:
    cursor: OperationalMapCursor
    topics: tuple[str, ...]
    recorded_at: datetime

    def payload(self) -> dict[str, object]:
        return {
            "cursor": self.cursor.encode(),
            "topics": list(self.topics),
            "recorded_at": self.recorded_at.isoformat(),
        }


def tail_operational_map_cursor(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
) -> OperationalMapCursor:
    """Return the final committed outbox sequence currently visible."""

    sequence = session.exec(
        _scope(
            select(OperationalMapEvent.sequence),
            project_id=project_id,
            tenant_id=tenant_id,
            project_branch_id=project_branch_id,
        )
        .order_by(col(OperationalMapEvent.sequence).desc())
        .limit(1)
    ).first()
    return OperationalMapCursor(sequence=int(sequence or 0))


def list_operational_map_invalidations(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    after: OperationalMapCursor,
    limit: int = OPERATIONAL_MAP_EVENT_BATCH,
) -> list[OperationalMapInvalidation]:
    """Read a complete forward page after ``after`` in commit-safe order."""

    safe_limit = max(1, min(limit, OPERATIONAL_MAP_EVENT_BATCH))
    rows = list(
        session.exec(
            _scope(
                select(OperationalMapEvent),
                project_id=project_id,
                tenant_id=tenant_id,
                project_branch_id=project_branch_id,
            )
            .where(col(OperationalMapEvent.sequence) > after.sequence)
            .order_by(col(OperationalMapEvent.sequence))
            .limit(safe_limit)
        ).all()
    )
    return [
        OperationalMapInvalidation(
            cursor=OperationalMapCursor(sequence=int(row.sequence or 0)),
            topics=tuple(row.topics),
            recorded_at=row.recorded_at,
        )
        for row in rows
    ]


def _scope(
    statement,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
):
    scoped = statement.where(col(OperationalMapEvent.project_id) == project_id)
    if tenant_id is None:
        scoped = scoped.where(col(OperationalMapEvent.tenant_id).is_(None))
    else:
        scoped = scoped.where(col(OperationalMapEvent.tenant_id) == tenant_id)
    return scoped.where(owned_by_clause(OperationalMapEvent, project_branch_id))


__all__ = [
    "OPERATIONAL_MAP_EVENT_BATCH",
    "OperationalMapCursor",
    "OperationalMapInvalidation",
    "list_operational_map_invalidations",
    "tail_operational_map_cursor",
]
