"""Retention-policy service helpers.

One policy row per ``(tenant_id, asset_kind)`` — enforced by the
unique constraint on the table. ``apply_policy`` is the
execution primitive consumed by both the scheduled task and the
admin "run now" endpoint.

Design notes:

- **Archive only.** ``apply_policy`` sets ``archived_at = now``
  on matching rows. Hard-delete of archived rows stays behind
  the existing admin-triggered ``/admin/retention/purge``
  endpoint (document-only in this release). Archiving is
  reversible; this separation guarantees the scheduler can
  never accidentally destroy data.

- **AssetKind registry-driven.** Every registered kind has an
  ``ArchiveMixin`` with an ``archived_at`` timestamp.
  ``apply_policy`` looks up the model via the registry so adding
  a new kind doesn't require touching this module.

- **Cutoff via updated_at.** The policy ages assets based on
  how long they've been untouched. ``updated_at`` advances on
  any write (``onupdate=utcnow`` on ``TimestampMixin``), so
  active assets naturally don't age out. Using ``created_at``
  would retire heavily-used historical assets that are still
  load-bearing.

- **Batch cap.** Each apply-run caps at ``MAX_ARCHIVES_PER_RUN``
  to keep scheduler tick latency bounded. The next tick picks
  up remaining rows; the policy row's ``last_archived_count``
  surfaces whether a backlog exists.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.models.operations.retention_policies import RetentionPolicy
from backend.modules.assets.registry import get_kind, model_for
from backend.modules.assets.types import AssetKind

logger = logging.getLogger(__name__)


# Per-run archive cap. Picked to keep the scheduled-task tick
# under ~1s on a typical deployment; the next tick takes the
# next slice. ``last_archived_count`` reveals whether the
# cap was hit.
MAX_ARCHIVES_PER_RUN = 2000


class PolicyNotFoundError(LookupError):
    """Lookup target missing. Endpoint translates to 404."""


class PolicyAlreadyExistsError(Exception):
    """Attempted to create a second policy for the same
    ``(tenant_id, asset_kind)`` tuple. Endpoint translates to
    409 — operators update the existing one rather than
    juggling overlapping rules."""


@dataclass(frozen=True)
class RetentionApplyResult:
    """Outcome of one ``apply_policy`` call."""

    policy_id: uuid.UUID
    asset_kind: str
    cutoff: datetime
    archived_count: int
    capped: bool


def create_policy(
    session: Session,
    *,
    asset_kind: AssetKind | str,
    archive_after_days: int,
    created_by: uuid.UUID,
    description: Optional[str] = None,
    enabled: bool = True,
    tenant_id: Optional[uuid.UUID] = None,
) -> RetentionPolicy:
    """Create a new policy. Raises
    :class:`PolicyAlreadyExistsError` on a uniqueness violation.
    Caller owns the commit.
    """
    # Normalize + validate the kind up front so the error
    # message names the offender cleanly, before hitting the
    # DB.
    kind_str = asset_kind.value if isinstance(asset_kind, AssetKind) else asset_kind
    # Will raise ValueError on unknown kind — mapped at the
    # endpoint layer to 422.
    kind = AssetKind(kind_str)
    from backend.modules.assets.registry import model_for

    model = model_for(kind)
    if not hasattr(model, "archived_at") or not hasattr(model, "updated_at"):
        raise ValueError(f"retention is not supported for asset kind {kind_str}")
    row = RetentionPolicy(
        asset_kind=kind_str,
        archive_after_days=archive_after_days,
        enabled=enabled,
        description=description,
        created_by=created_by,
        tenant_id=tenant_id,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as e:
        session.rollback()
        raise PolicyAlreadyExistsError(
            f"retention policy for kind={kind_str!r} already exists "
            "(disable or update it instead of creating a new one)"
        ) from e
    return row


def get_policy(session: Session, *, policy_id: uuid.UUID) -> Optional[RetentionPolicy]:
    return session.get(RetentionPolicy, policy_id)


def list_policies(session: Session, *, enabled_only: bool = False) -> list[RetentionPolicy]:
    """Return policies in stable (asset_kind, id) order.

    Sorting by asset_kind keeps the admin UI predictable as
    rows are reordered server-side vs. insertion order.
    """
    stmt = select(RetentionPolicy).order_by(RetentionPolicy.asset_kind, RetentionPolicy.id)
    if enabled_only:
        stmt = stmt.where(RetentionPolicy.enabled.is_(True))
    return list(session.scalars(stmt).all())


def update_policy(
    session: Session,
    *,
    policy_id: uuid.UUID,
    archive_after_days: Optional[int] = None,
    enabled: Optional[bool] = None,
    description: Optional[str] = None,
) -> RetentionPolicy:
    """Partial update. ``None`` for each field means "don't
    touch." Raises :class:`PolicyNotFoundError` on missing row.
    """
    row = session.get(RetentionPolicy, policy_id)
    if row is None:
        raise PolicyNotFoundError(f"policy {policy_id} not found")
    changed = False
    if archive_after_days is not None and archive_after_days != row.archive_after_days:
        if archive_after_days < 1:
            raise ValueError("archive_after_days must be >= 1")
        row.archive_after_days = archive_after_days
        changed = True
    if enabled is not None and enabled != row.enabled:
        row.enabled = enabled
        changed = True
    if description is not None and description != (row.description or ""):
        row.description = description or None
        changed = True
    if changed:
        session.add(row)
        session.flush()
    return row


def delete_policy(session: Session, *, policy_id: uuid.UUID) -> None:
    row = session.get(RetentionPolicy, policy_id)
    if row is None:
        raise PolicyNotFoundError(f"policy {policy_id} not found")
    session.delete(row)
    session.flush()


def apply_policy(
    session: Session,
    policy: RetentionPolicy,
    *,
    now: Optional[datetime] = None,
    max_archives: int = MAX_ARCHIVES_PER_RUN,
) -> RetentionApplyResult:
    """Archive every row of ``policy.asset_kind`` whose
    ``updated_at`` is older than ``policy.archive_after_days``
    and which is not already archived.

    Caps at ``max_archives`` rows per call (scheduler-tick
    safety). Updates ``policy.last_applied_at`` + ``last_archived_count``
    so operators can inspect recent activity without grepping
    logs.

    Caller owns the transaction commit.
    """
    if not policy.enabled:
        # Safety rail: disabled policies never mutate data.
        # Callers should filter to enabled before reaching
        # here, but defense-in-depth.
        return RetentionApplyResult(
            policy_id=policy.id,
            asset_kind=policy.asset_kind,
            cutoff=now or datetime.now(timezone.utc),
            archived_count=0,
            capped=False,
        )
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=policy.archive_after_days)

    info = get_kind(policy.asset_kind)
    model = model_for(policy.asset_kind)
    # Every registered kind has ArchiveMixin; defensively check
    # for the attribute in case a new kind is wired up without
    # the mixin.
    if not hasattr(model, "archived_at") or not hasattr(model, "updated_at"):
        logger.warning(
            "retention: kind=%s model=%s lacks archived_at/updated_at; skipping",
            policy.asset_kind,
            model.__name__,
        )
        policy.last_applied_at = now
        policy.last_archived_count = 0
        session.add(policy)
        session.flush()
        return RetentionApplyResult(
            policy_id=policy.id,
            asset_kind=policy.asset_kind,
            cutoff=cutoff,
            archived_count=0,
            capped=False,
        )
    # Select candidate ids + over-fetch by one to detect whether
    # the cap was hit without a separate COUNT.
    stmt = (
        select(model.id)
        .where(model.archived_at.is_(None))
        .where(model.updated_at < cutoff)
        .order_by(model.updated_at.asc(), model.id.asc())
        .limit(max_archives + 1)
    )
    # Scope to the policy's tenant. A NULL policy tenant_id
    # matches NULL-tenant rows ONLY — NOT every row. Once
    # tenant_id is populated on asset rows, pre-existing NULL-
    # tenant policies must NOT archive across every tenant.
    # Fails closed: legacy NULL-tenant policies scope to legacy
    # NULL-tenant rows; new tenants need their own policies.
    if policy.tenant_id is None:
        stmt = stmt.where(model.tenant_id.is_(None))
    else:
        stmt = stmt.where(model.tenant_id == policy.tenant_id)
    candidate_ids = list(session.scalars(stmt).all())
    capped = len(candidate_ids) > max_archives
    if capped:
        candidate_ids = candidate_ids[:max_archives]

    if candidate_ids:
        from sqlalchemy import update as sa_update

        update_stmt = sa_update(model).where(model.id.in_(candidate_ids)).values(archived_at=now)
        session.execute(update_stmt)

    policy.last_applied_at = now
    policy.last_archived_count = len(candidate_ids)
    session.add(policy)
    session.flush()

    logger.info(
        "retention: archived %d %s rows older than %s (capped=%s)",
        len(candidate_ids),
        info.display_plural,
        cutoff.isoformat(),
        capped,
    )
    return RetentionApplyResult(
        policy_id=policy.id,
        asset_kind=policy.asset_kind,
        cutoff=cutoff,
        archived_count=len(candidate_ids),
        capped=capped,
    )
