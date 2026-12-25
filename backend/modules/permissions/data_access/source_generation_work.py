"""Run one durable source-propagation generation in bounded, checkpointed batches.

A source change commits with its affected targets held. This worker derives and
withdraws the dependent decisions a few hundred at a time. Every batch proves
the exact generation is still the newest, its work is running under this attempt
and the lease is live, so a cancelled, superseded or expired run stops without
publishing. Only the final batch publishes, which releases the holds.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.work import WorkItem

BATCH = 250
STEP_LOCK_TIMEOUT = "5s"
STEP_STATEMENT_TIMEOUT = "120s"


def run_source_generation(session: Session, item: WorkItem) -> dict[str, Any]:
    adapter = item.payload.get("adapter")
    if adapter != "marking":
        raise ValueError(f"unsupported source generation adapter {adapter!r}")
    generation = uuid.UUID(str(item.payload["generation_id"]))
    while True:
        session.execute(text(f"SET LOCAL lock_timeout='{STEP_LOCK_TIMEOUT}'"))
        session.execute(text(f"SET LOCAL statement_timeout='{STEP_STATEMENT_TIMEOUT}'"))
        step = session.scalar(
            text("SELECT lodge_private.run_marking_generation_step(:g,:w,:a,:n)"),
            {"g": generation, "w": item.id, "a": item.attempts, "n": BATCH},
        )
        if step["state"] == "stale":
            session.rollback()
            return {"cancelled": True, "reason": "superseded, cancelled or lease lost"}
        if step["state"] == "published":
            handled = int(step["handled"])
            work.heartbeat(session, item, processed=handled, cursor="Published")
            return {"published": True, "handled": handled}
        handled = int(step["processed"])
        if not work.heartbeat(session, item, processed=handled, cursor=str(step.get("phase"))):
            session.rollback()
            return {"cancelled": True, "reason": "cancelled"}
        session.commit()
