"""Asset health metric read/write helpers.

Single entry points for the upsert + reverse lookups that the
worker and the admin dashboard share. Kept in one file so the
dedup-key contract (``tenant_id, asset_kind, asset_id, metric_name``)
is authored once and can't drift.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.health import AssetHealth
from backend.modules.assets import AssetKind

#: Must match ``uq_asset_health_asset_metric`` exactly, INCLUDING
#: ``project_branch_id``. ON CONFLICT resolves its target by matching an index,
#: so a shorter list here does not dedup more loosely, it fails to name the
#: constraint at all.
_DEDUP_KEYS = [
    "tenant_id",
    "asset_kind",
    "asset_id",
    "metric_name",
    "project_branch_id",
]


def record_health(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    metric_name: str,
    value: Optional[dict[str, Any]] = None,
    computed_at: Optional[datetime] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> AssetHealth:
    """Upsert one metric reading.

    Single round-trip via ``ON CONFLICT DO UPDATE ... RETURNING``
    so the worker can re-emit freely without a lookup-then-write
    race. The ``value`` and ``computed_at`` fields overwrite on
    conflict; ``id`` and ``created_at`` stay pinned.
    """
    now = computed_at or datetime.now(timezone.utc)
    values = {
        "id": uuid.uuid4(),
        "tenant_id": tenant_id,
        "asset_kind": asset_kind.value,
        "asset_id": asset_id,
        "metric_name": metric_name,
        "value": value,
        "computed_at": now,
        # STAMPED EXPLICITLY, because an embedded insert cannot be stamped for
        # us. The ambient hook rewrites parameterized DML, but ``pg_insert``
        # with ``.values()`` compiles the row into the statement, so the guard
        # can only check what is already there and refuses an insert that names
        # no branch. Unstamped, every health write raised BranchScopeViolation,
        # the scheduled task failed once per asset, and
        # the resulting retries wedged the shared scheduler tick
        # so no connector dispatched either.
        "project_branch_id": current_project_branch_id(),
    }
    insert_stmt = pg_insert(AssetHealth).values(**values)
    upsert_stmt = insert_stmt.on_conflict_do_update(
        index_elements=_DEDUP_KEYS,
        set_={
            "value": insert_stmt.excluded.value,
            "computed_at": insert_stmt.excluded.computed_at,
        },
    ).returning(AssetHealth)
    row = session.scalars(upsert_stmt).one()
    # On conflict the returned row is whatever Postgres had cached;
    # refresh to see the post-UPDATE state (matches the pattern
    # used by ``record_run_output``).
    session.refresh(row)
    return row


def get_asset_health(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AssetHealth]:
    """Every latest-value metric for one asset, newest reading first."""
    stmt = (
        select(AssetHealth)
        .where(col(AssetHealth.asset_kind) == asset_kind.value)
        .where(col(AssetHealth.asset_id) == asset_id)
        .order_by(col(AssetHealth.computed_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetHealth.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetHealth.tenant_id) == tenant_id)
    return list(session.scalars(stmt).all())


def health_by_metric(
    session: Session,
    *,
    metric_name: str,
    tenant_id: Optional[uuid.UUID] = None,
    limit: Optional[int] = None,
) -> list[AssetHealth]:
    """Every asset's reading for one metric — "who has the worst X?".

    Used by the dashboard's metric-summary tiles. Does NOT sort by
    value (the shape is producer-owned and we can't generically
    order JSONB); callers sort client-side after coercing.
    """
    stmt = (
        select(AssetHealth)
        .where(col(AssetHealth.metric_name) == metric_name)
        .order_by(col(AssetHealth.computed_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetHealth.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetHealth.tenant_id) == tenant_id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt).all())
