"""Resolve ``?branch=...`` and ``?as_of_transaction=...`` to a
concrete transaction id for the read path.

Read endpoints accept either or both query parameters; this helper
centralises the precedence + validation so the rules don't drift
between the preview endpoint, the rows endpoint, and any future
agent / connector reader.

Precedence:

1. Explicit ``transaction_id`` always wins. The most specific input.
2. If only ``branch_id`` is set, resolve to that branch's
   ``head_transaction_id``.
3. If both are set, ``transaction_id`` is honoured but it is also
   verified to be reachable from the branch's history. This guards
   against a UI bug that pairs an arbitrary branch with an arbitrary
   transaction; the explicit branch tells us which timeline the
   caller meant, so we should reject a transaction outside it.
4. If neither is set, the live tier picks the default
   (``DataTable.live_transaction_id``).

Errors raise :class:`BranchResolveError`; endpoints map this to a
404 (unknown branch / transaction) or 410 (archived branch).
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session, select

from backend.models.tables.branches import DataTableBranch
from backend.models.tables.transactions import DataTableTransaction


class BranchResolveError(Exception):
    """Raised when a ``?branch=`` / ``?as_of_transaction=`` pair
    can't be resolved to a single concrete transaction. Callers
    map this to 404 / 410 depending on context."""


# Maximum ancestry-walk depth when verifying a transaction is
# reachable from a branch's head. Production DataTables have on
# the order of hundreds-to-thousands of transactions in their
# entire lifetime; capping at 5000 means the worst case is a few
# hundred extra round-trips on a single GET, which is acceptable
# for a guard that runs only when the caller pinned a branch +
# txn pair. Bumping this number is fine when real workloads need
# it; the cap exists purely to bound a pathological cyclic-parent
# pointer DB state.
_MAX_ANCESTOR_WALK_DEPTH = 5000


def resolve_read_transaction(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    branch_id: Optional[uuid.UUID],
    transaction_id: Optional[uuid.UUID],
) -> Optional[uuid.UUID]:
    """Pin the read to a specific transaction id, or ``None`` to
    let the caller fall back to the DataTable's live tier.

    All branch / transaction lookups are scoped to ``datatable_id`` so
    a curious caller can't smuggle in another table's id and read
    cross-asset rows.
    """

    branch: Optional[DataTableBranch] = None
    if branch_id is not None:
        branch = session.scalars(
            select(DataTableBranch).where(
                DataTableBranch.id == branch_id,
                DataTableBranch.datatable_id == datatable_id,
            )
        ).first()
        if branch is None:
            raise BranchResolveError(f"Branch {branch_id} not found for DataTable {datatable_id}")
        if branch.archived_at is not None:
            raise BranchResolveError(f"Branch {branch.name} is archived; unarchive before reading")

    if transaction_id is not None:
        # Verify the transaction belongs to this DataTable. The
        # DuckDB layer does this too, but doing it here gives a
        # clean 404 from the resolver instead of a generic 5xx
        # bubbling out of the read path.
        txn = session.scalars(
            select(DataTableTransaction).where(
                DataTableTransaction.id == transaction_id,
                DataTableTransaction.datatable_id == datatable_id,
            )
        ).first()
        if txn is None:
            raise BranchResolveError(
                f"Transaction {transaction_id} not found for DataTable {datatable_id}"
            )
        if branch is not None:
            # Both inputs given — verify the transaction lives in
            # this branch's reachable history. Walks the parent_
            # transaction_id chain from the branch's head; the txn
            # is reachable iff it appears at some ancestor depth.
            #
            # We cannot use a ``committed_at`` timestamp comparison
            # as a proxy: branches can diverge from a shared
            # ancestor and accumulate independent commits, in which
            # case a sibling branch's transaction will have a
            # plausible-looking timestamp but is structurally NOT
            # in this branch's history. The walk catches that case;
            # the timestamp shortcut would silently serve wrong-
            # branch rows.
            if branch.head_transaction_id is None:
                raise BranchResolveError(f"Branch {branch.name} has no head transaction")
            current_id: Optional[uuid.UUID] = branch.head_transaction_id
            seen: set[uuid.UUID] = set()
            for _ in range(_MAX_ANCESTOR_WALK_DEPTH):
                if current_id is None:
                    break
                if current_id == transaction_id:
                    return transaction_id
                if current_id in seen:
                    # Defense-in-depth against a corrupted parent
                    # chain that loops back on itself; surface as
                    # a clean error instead of looping forever.
                    raise BranchResolveError(f"Branch {branch.name} parent chain has a cycle")
                seen.add(current_id)
                current = session.get(DataTableTransaction, current_id)
                if current is None:
                    break
                current_id = current.parent_transaction_id
            raise BranchResolveError(
                f"Transaction {transaction_id} is not reachable from branch {branch.name}'s history"
            )
        return transaction_id

    if branch is not None:
        # Branch-only: read from this branch's head. ``None`` head is
        # rare (a brand-new branch on a table that hasn't committed
        # yet); surface as an explicit error so the endpoint returns
        # something the UI can render rather than silently falling
        # back to live.
        if branch.head_transaction_id is None:
            raise BranchResolveError(f"Branch {branch.name} has no head transaction")
        return branch.head_transaction_id

    return None


__all__ = ["BranchResolveError", "resolve_read_transaction"]
