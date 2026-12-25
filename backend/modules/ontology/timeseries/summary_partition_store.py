"""Postgres slices of a summary snapshot, split by one group dimension.

See ``backend.models.summary_projection_partitions``. Every function takes the
caller's session and never opens its own (a read already holds a pooled
connection), and reads and writes run through the ORM so the exact-branch scope
and the tenant row-level-security policies apply as they do to the snapshot.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlmodel import Session, col

from backend.models.summary_projection_partitions import SummaryProjectionPartition

#: ``value`` of the row that marks a set as complete.
MARKER_VALUE = ""
#: ``dimension`` of a marker for a shape that is not sliced.
UNSLICED = ""


@dataclass(frozen=True)
class PartitionSet:
    revision: str
    #: ``UNSLICED`` when the shape was too small to be worth slicing.
    dimension: str
    #: Payload of each requested value that has a slice; absent values have no rows.
    payloads: dict[str, bytes]


def replace(
    session: Session,
    *,
    shape_id: str,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    revision: str,
    dimension: str,
    payloads: Mapping[str, bytes],
) -> None:
    """Replace the shape's whole set with this revision's, in one transaction."""

    session.execute(
        delete(SummaryProjectionPartition).where(
            col(SummaryProjectionPartition.shape_id) == shape_id
        )
    )
    for value, payload in [(MARKER_VALUE, b""), *payloads.items()]:
        session.add(
            SummaryProjectionPartition(
                project_id=project_id,
                tenant_id=tenant_id,
                shape_id=shape_id,
                dimension=dimension,
                value=value,
                revision=revision,
                payload=payload,
            )
        )
    session.commit()


def load(session: Session, shape_id: str, values: list[str]) -> PartitionSet | None:
    """The marker of the shape's set and the slices for ``values``, or ``None`` without a set."""

    rows = session.execute(
        select(
            col(SummaryProjectionPartition.value),
            col(SummaryProjectionPartition.dimension),
            col(SummaryProjectionPartition.revision),
            col(SummaryProjectionPartition.payload),
        ).where(
            col(SummaryProjectionPartition.shape_id) == shape_id,
            col(SummaryProjectionPartition.value).in_([MARKER_VALUE, *values]),
        )
    ).all()
    marker = next((row for row in rows if row[0] == MARKER_VALUE), None)
    if marker is None:
        return None
    return PartitionSet(
        revision=marker[2],
        dimension=marker[1],
        payloads={
            row[0]: bytes(row[3]) for row in rows if row[0] != MARKER_VALUE and row[2] == marker[2]
        },
    )


def revision_of(session: Session, shape_id: str) -> str | None:
    """Revision of the shape's set, read from its marker."""

    return session.execute(
        select(col(SummaryProjectionPartition.revision)).where(
            col(SummaryProjectionPartition.shape_id) == shape_id,
            col(SummaryProjectionPartition.value) == MARKER_VALUE,
        )
    ).scalar_one_or_none()


__all__ = ["MARKER_VALUE", "UNSLICED", "PartitionSet", "load", "replace", "revision_of"]
