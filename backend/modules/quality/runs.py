"""Write + read helpers for the ``quality_runs`` history table.

Append-only: :func:`record_quality_run` always inserts. Readers split
into two canonical shapes — the "latest per rule" (dashboard tiles)
and per-rule / per-asset histories (drill-down views). Kept separate
from the rule-CRUD module (``rules.py``) so an evaluator import
doesn't need to pull in CRUD validation helpers.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.operations.quality_runs import QualityRun
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.assets import AssetKind

Outcome = Literal["pass", "fail", "error"]

VALID_OUTCOMES: tuple[str, ...] = ("pass", "fail", "error")


class InvalidOutcomeError(ValueError):
    """Raised when the evaluator hands in a non-canonical outcome."""


def record_quality_run(
    session: Session,
    *,
    rule: DataQualityRule,
    outcome: str,
    metric: Optional[dict[str, Any]] = None,
    message: Optional[str] = None,
    ran_at: Optional[datetime] = None,
) -> QualityRun:
    """Insert one evaluator outcome. Denormalizes the rule's name +
    type + asset refs so the history stays readable after the rule
    is deleted or renamed.
    """
    if outcome not in VALID_OUTCOMES:
        raise InvalidOutcomeError(f"outcome must be one of {VALID_OUTCOMES!r}, got {outcome!r}")
    run = QualityRun(
        tenant_id=rule.tenant_id,
        rule_id=rule.id,
        rule_name=rule.name,
        rule_type=rule.rule_type,
        asset_kind=rule.asset_kind,
        asset_id=rule.asset_id,
        outcome=outcome,
        metric=metric,
        message=message,
        ran_at=ran_at or datetime.now(timezone.utc),
    )
    session.add(run)
    session.flush()
    return run


def latest_run_per_rule(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    include_all_tenants: bool = False,
) -> dict[uuid.UUID, QualityRun]:
    """Map of ``rule_id → latest QualityRun``. Drives the dashboard's
    per-rule status tile without a window function in Python.

    Uses ``DISTINCT ON`` for a single round-trip. Rules that have
    never been evaluated are absent from the result — callers joining
    to ``data_quality_rules`` handle the missing case as "not yet
    run".
    """
    # ``DISTINCT ON`` needs the driving column to match the first sort
    # key, then ties broken by ``ran_at DESC`` to pick the latest.
    stmt = (
        select(QualityRun)
        .where(col(QualityRun.rule_id).isnot(None))
        .order_by(col(QualityRun.rule_id), col(QualityRun.ran_at).desc())
        .distinct(col(QualityRun.rule_id))
    )
    if not include_all_tenants and tenant_id is None:
        stmt = stmt.where(col(QualityRun.tenant_id).is_(None))
    elif not include_all_tenants:
        stmt = stmt.where(col(QualityRun.tenant_id) == tenant_id)
    out: dict[uuid.UUID, QualityRun] = {}
    for r in session.scalars(stmt).all():
        if r.rule_id is not None:
            out[r.rule_id] = r
    return out


def runs_for_rule(
    session: Session,
    rule_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    limit: Optional[int] = 50,
) -> list[QualityRun]:
    """History for one rule, newest first. Default limit keeps the
    per-rule detail page's payload bounded; callers that want
    everything pass ``limit=None``."""
    stmt = (
        select(QualityRun)
        .where(col(QualityRun.rule_id) == rule_id)
        .order_by(col(QualityRun.ran_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(QualityRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(QualityRun.tenant_id) == tenant_id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt).all())


def runs_for_asset(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    limit: Optional[int] = 100,
) -> list[QualityRun]:
    """Every run against one asset across every rule, newest first.
    Drives the per-asset data-quality tab."""
    stmt = (
        select(QualityRun)
        .where(col(QualityRun.asset_kind) == asset_kind.value)
        .where(col(QualityRun.asset_id) == asset_id)
        .order_by(col(QualityRun.ran_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(QualityRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(QualityRun.tenant_id) == tenant_id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt).all())


def outcome_counts(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    since: Optional[datetime] = None,
) -> dict[str, int]:
    """Aggregate outcome counts across the tenant — feeds the
    dashboard's summary strip. ``since`` narrows to a window.
    """
    stmt = sa.select(
        col(QualityRun.outcome),
        sa.func.count().label("n"),
    ).group_by(col(QualityRun.outcome))
    if tenant_id is None:
        stmt = stmt.where(col(QualityRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(QualityRun.tenant_id) == tenant_id)
    if since is not None:
        stmt = stmt.where(col(QualityRun.ran_at) >= since)
    out: dict[str, int] = {o: 0 for o in VALID_OUTCOMES}
    for outcome, n in session.execute(stmt).all():
        out[outcome] = int(n)
    return out
