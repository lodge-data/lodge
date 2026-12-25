"""Scheduled per-kind retention-policy task.

Distinct from the older ``retention_task.run_scheduled_retention_purge``
which hard-deletes soft-deleted documents. That one is destructive
+ document-only; this one is reversible + covers every asset kind.

Each tick iterates enabled :class:`RetentionPolicy` rows and
applies them via :func:`apply_policy`. Per-policy failures are
isolated (one broken kind can't stop another kind's archive);
the aggregate outcome is emitted to the audit log.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.retention import apply_policy, list_policies

logger = logging.getLogger(__name__)


def run_scheduled_retention_policies(session: Session) -> None:
    """Apply every enabled retention policy. Emits
    ``retention.apply.scheduled`` audit event with a summary
    when any archive work was done."""
    policies = list_policies(session, enabled_only=True)
    total_archived = 0
    per_kind: dict[str, int] = {}
    failed: list[str] = []
    capped_kinds: list[str] = []
    for policy in policies:
        try:
            result = apply_policy(session, policy)
            session.commit()
            total_archived += result.archived_count
            per_kind[policy.asset_kind] = per_kind.get(policy.asset_kind, 0) + result.archived_count
            if result.capped:
                capped_kinds.append(policy.asset_kind)
        except Exception:
            # One policy's failure must not stop the others. The
            # session needs a rollback so the next iteration
            # starts in a clean tx.
            logger.exception(
                "retention policy apply failed: id=%s kind=%s",
                policy.id,
                policy.asset_kind,
            )
            session.rollback()
            failed.append(policy.asset_kind)

    # Audit when there was real activity (archive count or
    # failure or a cap hit signalling backlog). Operators
    # inspecting the log can see "kind X keeps capping" and
    # raise the MAX_ARCHIVES_PER_RUN or spread the schedule.
    if total_archived > 0 or failed or capped_kinds:
        record_event(
            session=session,
            event_type="retention.apply.scheduled",
            outcome="failure" if failed else "success",
            details={
                "total_archived": total_archived,
                "per_kind": per_kind,
                "failed_kinds": failed,
                "capped_kinds": capped_kinds,
                "policy_count": len(policies),
            },
        )
