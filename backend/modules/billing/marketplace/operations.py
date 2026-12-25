"""Apply Microsoft Marketplace webhook operations, each once.

The webhook route authenticates Microsoft's call and re-reads the operation
from the Operations API, so what is applied here is Microsoft's own record of
the operation, never the request body. Microsoft waits on Lodge's answer for
a plan change, a quantity change and a reinstatement; every other action is
a notification.

| Action | Effect |
|---|---|
| ChangePlan | The new plan, held to its allowances, or refused for a plan Lodge lacks |
| ChangeQuantity | Refused: Lodge plans are flat rate, not per seat |
| Reinstate | Writable again |
| Suspend | Read-only, data kept |
| Unsubscribe | Canceled; data deleted after the retention period |
| Renew, Subscribe | Recorded |
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from backend.models.usage.billing import MarketplaceOperation, MarketplaceSubscription
from backend.modules.billing.marketplace.client import Operation
from backend.modules.billing.marketplace.subscriptions import (
    MICROSOFT,
    MarketplaceRefused,
    change_plan,
    mirror_status,
    subscription_row,
)

logger = logging.getLogger(__name__)

#: Actions Microsoft waits on an answer for (Success or Failure).
_ANSWERED_ACTIONS = frozenset({"ChangePlan", "ChangeQuantity", "Reinstate"})
#: Outcomes Lodge answers Success for; any other outcome of an answered action is a Failure.
_ACCEPTED = frozenset({"plan_changed", "reinstated"})
#: Actions that move the subscription to a state: (Lodge status, outcome).
_STATE_ACTIONS = {
    "Reinstate": ("subscribed", "reinstated"),
    "Suspend": ("suspended", "suspended"),
    "Unsubscribe": ("unsubscribed", "unsubscribed"),
}
#: Actions Lodge only records. Subscribe is sent only for offers Microsoft
#: activates itself; Lodge activates from the landing page, which recorded it.
_RECORDED_ACTIONS = {
    "ChangeQuantity": "quantity_not_supported",
    "Renew": "renewed",
    "Subscribe": "subscribe_recorded",
}


@dataclass(frozen=True)
class Applied:
    """What Lodge did with an operation, and the answer Microsoft is owed, if any."""

    outcome: str
    answer: bool | None


def _answer(action: str, outcome: str) -> bool | None:
    return (outcome in _ACCEPTED) if action in _ANSWERED_ACTIONS else None


def _apply(session: Session, row: MarketplaceSubscription | None, operation: Operation) -> str:
    if row is None:
        return "unknown_subscription"
    action = operation.action
    if action == "ChangePlan":
        return "plan_changed" if change_plan(session, row, operation.plan_id) else "unknown_plan"
    if action in _STATE_ACTIONS:
        status, outcome = _STATE_ACTIONS[action]
        mirror_status(session, row, status, reason=f"microsoft_{action.lower()}")
        return outcome
    return _RECORDED_ACTIONS.get(action, "unhandled")


def apply_operation(session: Session, operation: Operation) -> Applied:
    """Apply one verified operation exactly once. The caller commits.

    A redelivered operation is not applied again, but its answer is
    returned again, so a failed report to Microsoft is retried with the same
    answer. Any exception leaves nothing recorded, so Microsoft's redelivery
    applies the operation afresh.
    """
    claimed = session.execute(
        insert(MarketplaceOperation)
        .values(
            id=operation.id,
            marketplace=MICROSOFT,
            subscription_external_id=operation.subscription_id,
            action=operation.action,
            outcome="processing",
        )
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(col(MarketplaceOperation.id))
    ).first()
    if claimed is None:
        stored = session.exec(
            select(MarketplaceOperation).where(MarketplaceOperation.id == operation.id)
        ).one()
        return Applied(outcome="duplicate", answer=_answer(stored.action, stored.outcome))
    row = subscription_row(session, operation.subscription_id)
    try:
        with session.begin_nested():
            outcome = _apply(session, row, operation)
    except MarketplaceRefused as exc:
        logger.error(
            "Rejected Microsoft operation %s (%s): %s", operation.id, operation.action, exc
        )
        outcome = exc.code
    session.execute(
        update(MarketplaceOperation)
        .where(col(MarketplaceOperation.id) == operation.id)
        .values(outcome=outcome, tenant_id=row.tenant_id if row is not None else None)
    )
    logger.info("Microsoft operation %s (%s): %s", operation.id, operation.action, outcome)
    return Applied(outcome=outcome, answer=_answer(operation.action, outcome))


__all__ = ["Applied", "apply_operation"]
