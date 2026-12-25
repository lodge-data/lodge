"""Resolve a user's persisted checkouts into a per-table transaction
override dict.

The agent SQL path (``ExecProjectSqlTool`` / ``QueryProjectSqlTool``)
calls ``checkout_overrides_for_user(...)`` before passing the dict
into ``query_multi_table`` / ``query_multi_table_arrow`` so reads
honour the user's active branch + time-travel pins.

Resolution rules (per row in ``data_table_checkouts``):

1. If ``transaction_id`` is set, that's the override. This is
   the time-travel ("detached") case.
2. Else use the branch's ``head_transaction_id``. This is the
   default ``clean`` case where the user is at the tip of the
   branch.
3. A row whose branch was archived out from under the user is
   dropped from the result. The :func:`get_table_checkout`
   endpoint already sweeps these on next access; the agent
   path is read-only and shouldn't write back. Returning no
   override for a stale row falls back to the live transaction
   — same behaviour as if no checkout existed.
"""

from __future__ import annotations

import logging
import uuid
from typing import Iterable, Optional

from sqlmodel import Session, col, select

from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import DataTableCheckout

logger = logging.getLogger(__name__)


def checkout_overrides_for_user(
    session: Session,
    *,
    user_id: Optional[uuid.UUID],
    datatable_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    """Return ``{datatable_id: transaction_id}`` for the user's
    active checkouts on the given DataTables.

    Tables with no checkout row, or whose checkout points at an
    archived branch, are simply absent from the dict — the caller
    falls back to ``DataTable.live_transaction_id`` for those.

    A ``user_id`` of ``None`` (anonymous / sysadmin context with
    no actor) returns an empty dict; all reads use the live tier.

    **Tenant scoping:** the lookup is implicitly tenant-scoped via
    ``datatable_ids``. The agent SQL tools build that list from
    ``DataTable.project_id == self._project_id``, and a project
    belongs to exactly one tenant. So a checkout row from a
    different tenant cannot appear in the result regardless of
    whether ``user_id`` is reused across tenants. Callers that
    bypass that project filter (none today) would need to scope
    on ``DataTableCheckout.tenant_id`` themselves.
    """
    table_ids = list(datatable_ids)
    if user_id is None or not table_ids:
        return {}

    checkouts = session.scalars(
        select(DataTableCheckout).where(
            DataTableCheckout.user_id == user_id,
            DataTableCheckout.datatable_id.in_(table_ids),  # type: ignore[attr-defined]
        )
    ).all()
    if not checkouts:
        return {}

    # Resolve branches in one round trip rather than N+1.
    branch_ids = {c.branch_id for c in checkouts}
    branches = session.scalars(
        select(DataTableBranch).where(
            DataTableBranch.id.in_(branch_ids),  # type: ignore[attr-defined]
            col(DataTableBranch.archived_at).is_(None),
        )
    ).all()
    branch_by_id = {b.id: b for b in branches}

    overrides: dict[uuid.UUID, uuid.UUID] = {}
    for checkout in checkouts:
        branch = branch_by_id.get(checkout.branch_id)
        if branch is None:
            # Branch was archived out from under the user — fall
            # back to live by omitting from the override dict.
            logger.info(
                "Stale checkout: branch %s archived for user=%s table=%s; "
                "falling back to live transaction",
                checkout.branch_id,
                user_id,
                checkout.datatable_id,
            )
            continue
        target = checkout.transaction_id or branch.head_transaction_id
        if target is None:
            # Branch's head_transaction_id is NULL — either a
            # brand-new branch with no commits yet, or the head was
            # pruned via the FK's ``ON DELETE SET NULL``. Either
            # way the user's checkout cannot be honoured; log so
            # operators can diagnose the silent fallback to live
            # rather than have it look like the checkout never
            # existed.
            logger.warning(
                "Checkout for user=%s table=%s points at branch=%s "
                "with no head_transaction_id; falling back to live",
                user_id,
                checkout.datatable_id,
                branch.id,
            )
            continue
        overrides[checkout.datatable_id] = target
    return overrides


__all__ = ["checkout_overrides_for_user"]
