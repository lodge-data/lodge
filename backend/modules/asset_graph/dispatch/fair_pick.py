"""Pick due asset-graph executions in fair turns across tenants.

Asset-graph work is queued as ``asset_graph_executions`` rows and a drain
message runs the rows it picks, one after another. Picked oldest-first, a
tenant with many projects whose card rebuilds come due on a timer filled
every drain and held every worker slot while another tenant's manual
projection waited. The drain now picks from a wider window of due rows in
fair-turn order (``backend.core.runtime.fair_turns``): rows a person started
(``source`` beginning ``manual``) first, then the tenant running the fewest
executions, then the one that started one least recently. Inside one
tenant's project the existing preference holds: retry-priority assets, then
the longest wait.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_
from sqlmodel import Session, col, select

from backend.core.runtime.fair_turns import (
    BACKGROUND,
    INTERACTIVE,
    Service,
    fair_order,
    owed_ahead,
)
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus

#: How many due rows are considered for each row a drain takes.
FAIR_WINDOW_FACTOR = 5

MANUAL_SOURCE_PREFIX = "manual"


@dataclass(frozen=True)
class _Candidate:
    row: AssetGraphExecution
    priority: int
    rank: int = 0

    @property
    def id(self) -> uuid.UUID:
        return self.row.id

    @property
    def tenant_id(self) -> uuid.UUID | None:
        return self.row.tenant_id

    @property
    def project_id(self) -> str:
        # Partitioned assets are keyed per project; others group by asset.
        return self.row.partition_key or self.row.asset_key

    @property
    def created_at(self) -> datetime | None:
        return self.row.next_attempt_at or self.row.created_at


def is_interactive(row: AssetGraphExecution) -> bool:
    return (row.source or "").startswith(MANUAL_SOURCE_PREFIX)


def _priority(row: AssetGraphExecution) -> int:
    return INTERACTIVE if is_interactive(row) else BACKGROUND


def tenant_service(
    session: Session, tenant_ids: set[uuid.UUID | None]
) -> dict[uuid.UUID | None, Service]:
    """Running executions and latest start per tenant, in one grouped read.

    Covers ``tenant_ids`` and every tenant running an execution, since every
    running tenant competes for the even share interactive work is held to.
    """

    if not tenant_ids:
        return {}
    known = [tenant_id for tenant_id in tenant_ids if tenant_id is not None]
    tenant = col(AssetGraphExecution.tenant_id)
    running = col(AssetGraphExecution.status) == AssetGraphExecutionStatus.RUNNING
    scopes = [running, *([tenant.in_(known)] if known else [])]
    if None in tenant_ids:
        scopes.append(tenant.is_(None))
    rows = session.exec(
        select(
            tenant,
            func.count().filter(running),
            func.max(AssetGraphExecution.last_started_at),
        )
        .where(or_(*scopes))
        .group_by(tenant)
    ).all()
    return {
        tenant_id: Service(live=int(live or 0), last_claimed_at=last_started)
        for tenant_id, live, last_started in rows
    }


def fair_pick(
    session: Session,
    rows: Sequence[AssetGraphExecution],
    *,
    limit: int,
    priority_assets: frozenset[str],
) -> list[AssetGraphExecution]:
    """The ``limit`` rows owed the next turns, from ``rows`` already due."""

    if limit <= 0 or not rows:
        return []
    candidates = [
        _Candidate(
            row=row,
            priority=_priority(row),
            rank=0 if row.asset_key in priority_assets else 1,
        )
        for row in rows
    ]
    order = fair_order(
        candidates,
        tenant_service=tenant_service(session, {row.tenant_id for row in rows}),
    )
    return [candidate.row for candidate in order[:limit]]


def owes_turn(session: Session, *, holder: AssetGraphExecution, row: AssetGraphExecution) -> bool:
    """Whether ``holder``, another tenant's due row, is owed a turn before ``row``.

    A drain runs its rows one after another. Between rows it gives the slot up
    when another tenant's work is owed it: interactive work ahead of background
    work while its tenant is within its share, otherwise a tenant running
    fewer executions. Ties keep the pass going.
    """

    if holder.tenant_id == row.tenant_id:
        return False
    tenants = {holder.tenant_id, row.tenant_id}
    return owed_ahead(
        _Candidate(row=holder, priority=_priority(holder)),
        _Candidate(row=row, priority=_priority(row)),
        tenant_service=tenant_service(session, tenants),
        waiting_tenants=tenants,
    )


def interactive_first(rows: Sequence[AssetGraphExecution]) -> list[AssetGraphExecution]:
    """A drain runs its rows in order; work a person started runs first."""

    return sorted(rows, key=lambda row: not is_interactive(row))


__all__ = [
    "FAIR_WINDOW_FACTOR",
    "fair_pick",
    "interactive_first",
    "is_interactive",
    "owes_turn",
]
