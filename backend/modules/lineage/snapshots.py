"""Which source snapshots re-observed a lineage edge.

A tabular row edge is written once; each source snapshot that observed the
row is a pin in ``asset_edge_snapshots``. Readers that used to show the
snapshot from an edge locator read it from here instead.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class EdgeSnapshots:
    count: int
    latest_transaction_id: uuid.UUID
    latest_at: datetime


def edge_snapshots(
    session: Session, edge_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, EdgeSnapshots]:
    """Pin count and latest pinned snapshot per edge, in one read."""

    ids = list(dict.fromkeys(edge_ids))
    if not ids:
        return {}
    rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (pin.edge_id) pin.edge_id,
                   count(*) OVER (PARTITION BY pin.edge_id) AS pins,
                   pin.transaction_id, pin.created_at
            FROM asset_edge_snapshots pin
            WHERE pin.edge_id = ANY(CAST(:ids AS uuid[]))
            ORDER BY pin.edge_id, pin.created_at DESC, pin.transaction_id DESC
            """
        ),
        {"ids": ids},
    ).all()
    return {
        row.edge_id: EdgeSnapshots(
            count=int(row.pins),
            latest_transaction_id=row.transaction_id,
            latest_at=row.created_at,
        )
        for row in rows
    }


def group_snapshots(
    summaries: dict[uuid.UUID, EdgeSnapshots], edge_ids: Iterable[uuid.UUID]
) -> EdgeSnapshots | None:
    """One summary for several edges shown as a single lineage edge."""

    present = [summaries[edge_id] for edge_id in edge_ids if edge_id in summaries]
    if not present:
        return None
    latest = max(present, key=lambda item: (item.latest_at, str(item.latest_transaction_id)))
    return EdgeSnapshots(
        count=sum(item.count for item in present),
        latest_transaction_id=latest.latest_transaction_id,
        latest_at=latest.latest_at,
    )
