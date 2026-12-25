"""GDPR Article 17: right to erasure.

Walks the same :data:`EXPORT_MANIFEST` as the portability
export, but with a mutation per-entry based on the spec's
``erase`` strategy:

- ``delete``: drop every row where the column equals the user's
  id (personal data: api_keys, conversations, notifications,
  telemetry).
- ``nullify``: set the column to NULL on every matching row
  (attribution-only refs on records that survive: asset_tags,
  reports, etc.).
- ``reassign``: set the column to ``heir_user_id`` on every
  matching row (NOT-NULL refs on survive-the-user records:
  owned projects, published datasets).
- ``retain``: no-op. Used for audit_log + domain_events where
  GDPR Art 17(3)'s legal-obligation / legal-claims exemption
  applies AND the audit hash chain requires the actor fields
  to remain immutable.

### User-row tombstone (NOT delete)

The User row itself is **tombstoned**, not deleted. Every PII
field is scrubbed (email becomes a synthetic
``erased-<uuid>@deleted.lodge.local`` address, display name
is ``[erased user]``, ``hashed_password`` / ``external_id`` /
``auth_provider`` all zeroed, ``is_active=False``). The PK
persists.

Why this matters: ``audit_log.actor_user_id`` FKs with
``ON DELETE SET NULL``. A naive ``DELETE FROM users`` would
auto-nullify that column on every retained audit row — which
the audit hash chain canonicalizes. Every such row's stored
hash would then mismatch the canonical payload, and
:func:`verify_chain` would report the whole chain tampered.
Tombstoning preserves the FK + the chain. From the data
subject's perspective, the PII is gone; from the auditor's
perspective, the chain remains intact and verifiable.

### Ordering

All per-entry operations run inside a single transaction, then
the User tombstone lands at the very end. Processing order:

1. ``delete`` entries first. Drops child rows.
2. ``nullify`` entries next. Clears attribution refs.
3. ``reassign`` entries last. Transfers ownership to the heir.
4. User row scrubbed + marked inactive.

### Heir validation

A ``reassign`` strategy requires a valid heir. The endpoint
layer validates ``heir_user_id`` exists, is active, and is not
the target of erasure. When NO ``reassign`` specs match any
rows (the user had no owned projects / publications), the heir
is optional.

### Dry run

``dry_run=True`` (default in the endpoint) returns the counts
each strategy WOULD affect, without mutating. Rolled back at
the end of the function. Operators should confirm the preview
before committing.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import delete, update
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.modules.compliance.user_export import (
    EXPORT_MANIFEST,
    EraseStrategy,
    ExportSpec,
)

logger = logging.getLogger(__name__)


class EraseError(Exception):
    """Erasure cannot proceed — operator-visible message."""


@dataclass(frozen=True)
class SectionReport:
    """One manifest entry's outcome."""

    label: str
    strategy: EraseStrategy
    rows_affected: int


@dataclass(frozen=True)
class ErasureReport:
    """The full execution report.

    ``dry_run`` is the mode the caller requested. When True,
    all operations are rolled back before return, so the
    counts reflect what would have changed.
    """

    user_id: uuid.UUID
    heir_user_id: Optional[uuid.UUID]
    dry_run: bool
    sections: list[SectionReport]
    retained_sections: list[str]
    user_row_deleted: bool
    total_rows_affected: int


def _rows_affected(
    session: Session,
    spec: ExportSpec,
    user_id: uuid.UUID,
) -> int:
    """Count of rows matching the spec — used for dry-run
    preview + actual-execution before-and-after reports."""
    if spec.custom_query is not None:
        # Custom queries return iterable of rows; count them.
        # For ``Message`` scoped via Conversation, this counts
        # every message in every conversation the user owns.
        return len(list(spec.custom_query(session, user_id)))
    column = getattr(spec.model, spec.column, None)
    if column is None:
        return 0
    from sqlalchemy import func

    stmt = select(func.count()).select_from(spec.model).where(column == user_id)
    return int(session.execute(stmt).scalar() or 0)


def _execute_spec(
    session: Session,
    spec: ExportSpec,
    user_id: uuid.UUID,
    heir_user_id: Optional[uuid.UUID],
) -> int:
    """Run one manifest entry against the DB. Returns rows
    affected. Assumes caller is inside a transaction it will
    commit or roll back.
    """
    if spec.erase == "retain":
        # No-op by design — see module docstring for legal
        # basis.
        return 0
    if spec.custom_query is not None:
        # Custom-query specs enumerate rows; for erase, turn
        # that into an id-IN delete. Only ``delete`` is
        # implemented for custom_query today; other strategies
        # are out of scope for the one existing consumer.
        assert spec.erase == "delete", (
            f"custom_query spec {spec.label!r} with erase={spec.erase!r} not supported"
        )
        rows = list(spec.custom_query(session, user_id))
        if not rows:
            return 0
        ids = [r.id for r in rows]
        stmt = delete(spec.model).where(spec.model.id.in_(ids))
        result = session.execute(stmt)
        return int(result.rowcount or 0)

    column = getattr(spec.model, spec.column, None)
    if column is None:
        logger.warning(
            "erase manifest entry references missing column %s.%s",
            spec.model.__name__,
            spec.column,
        )
        return 0

    if spec.erase == "delete":
        stmt = delete(spec.model).where(column == user_id)
        return int(session.execute(stmt).rowcount or 0)
    if spec.erase == "nullify":
        stmt = update(spec.model).where(column == user_id).values({spec.column: None})
        return int(session.execute(stmt).rowcount or 0)
    if spec.erase == "reassign":
        if heir_user_id is None:
            # ``validate_heir`` rejects up front when any
            # reassign spec has matching rows + no heir. Zero-
            # row reassign is a safe no-op here (the update
            # would affect nothing anyway).
            return 0
        stmt = update(spec.model).where(column == user_id).values({spec.column: heir_user_id})
        return int(session.execute(stmt).rowcount or 0)
    raise EraseError(f"unknown erase strategy {spec.erase!r}")


def _specs_requiring_heir(user_id: uuid.UUID, session: Session) -> list[str]:
    """Return labels of ``reassign`` specs that currently have
    matching rows for this user. If empty, heir is optional.
    """
    labels: list[str] = []
    for spec in EXPORT_MANIFEST:
        if spec.erase != "reassign":
            continue
        if _rows_affected(session, spec, user_id) > 0:
            labels.append(spec.label)
    return labels


def validate_heir(
    session: Session,
    *,
    user_id: uuid.UUID,
    heir_user_id: Optional[uuid.UUID],
) -> None:
    """Raise :class:`EraseError` unless ``heir_user_id`` is a
    valid target for ``reassign`` specs. Safe to call inside or
    outside a transaction — read-only.

    Rules:
    - ``heir_user_id`` must never equal ``user_id`` (sanity
      check regardless of whether any reassignment is needed —
      a self-heir request indicates a confused caller).
    - If the user has no rows needing reassignment, heir may
      be ``None``.
    - If heir is provided, it must exist, differ from the user,
      and be active + admin (ownership transfer is sensitive).
    """
    # Self-heir check first — runs even when no reassignment
    # is pending so a caller can't slip it past the "no rows
    # needed" early return.
    if heir_user_id is not None and heir_user_id == user_id:
        raise EraseError("heir_user_id must differ from the erasure target")
    needs = _specs_requiring_heir(user_id, session)
    if not needs:
        return
    if heir_user_id is None:
        raise EraseError(
            f"heir_user_id is required — these sections have "
            f"owned rows that must be reassigned: {needs}"
        )
    heir = session.get(User, heir_user_id)
    if heir is None or not heir.is_active:
        raise EraseError("heir_user_id does not reference an active user")
    if not heir.is_admin:
        raise EraseError(
            "heir_user_id must be an admin — ownership transfer is "
            "sensitive + should not land on a non-admin target"
        )


def erase_user_data(
    session: Session,
    *,
    user_id: uuid.UUID,
    heir_user_id: Optional[uuid.UUID] = None,
    dry_run: bool = True,
) -> ErasureReport:
    """Execute erasure (or preview it). Caller owns the commit
    ONLY when ``dry_run=False``. When ``dry_run=True``, this
    function rolls back internally before returning; the caller
    MUST NOT commit.

    The admin endpoint wraps this with audit-event emission on
    success so a permanent trail of the erasure lands in the
    hash-chained audit log.
    """
    if session.get(User, user_id) is None:
        raise EraseError(f"user {user_id} not found")
    validate_heir(session, user_id=user_id, heir_user_id=heir_user_id)

    sections: list[SectionReport] = []
    retained: list[str] = []
    # Group specs by strategy + order the buckets so children
    # are processed before the parent User row. Delete first,
    # then nullify, then reassign — this keeps the FK-holding
    # rows clean for the final User delete.
    ordered_strategies: tuple[EraseStrategy, ...] = (
        "delete",
        "nullify",
        "reassign",
    )
    total_affected = 0
    for strategy in ordered_strategies:
        for spec in EXPORT_MANIFEST:
            if spec.erase != strategy:
                continue
            if spec.label == "user":
                # The User row is the finalization step; don't
                # delete it mid-iteration.
                continue
            affected = _execute_spec(session, spec, user_id, heir_user_id)
            sections.append(
                SectionReport(
                    label=spec.label,
                    strategy=strategy,
                    rows_affected=affected,
                )
            )
            total_affected += affected

    # Record the retained sections for operator visibility —
    # this is the GDPR Art 17(3) disclosure surface.
    for spec in EXPORT_MANIFEST:
        if spec.erase == "retain" and spec.label != "user":
            retained.append(spec.label)

    # Final step: **tombstone** the User row. A raw DELETE
    # would cascade ``SET NULL`` on every audit_log row that
    # references the erased user as actor — breaking the audit
    # hash chain (the canonicalization includes
    # ``actor_user_id``). Tombstoning preserves the FK while
    # scrubbing every PII field. See module docstring.
    user_row_deleted = False
    user = session.get(User, user_id)
    if user is not None:
        user.email = f"erased-{user.id}@deleted.lodge.local"
        user.display_name = "[erased user]"
        user.is_active = False
        user.hashed_password = None
        user.external_id = None
        user.auth_provider = "erased"
        session.add(user)
        # Report flag stays semantically accurate from the
        # caller's perspective ("user's personal data has been
        # erased") even though the row itself persists as a
        # tombstone.
        user_row_deleted = True

    session.flush()

    if dry_run:
        session.rollback()
    # Caller commits on real runs.

    return ErasureReport(
        user_id=user_id,
        heir_user_id=heir_user_id,
        dry_run=dry_run,
        sections=sections,
        retained_sections=retained,
        user_row_deleted=user_row_deleted,
        total_rows_affected=total_affected,
    )
