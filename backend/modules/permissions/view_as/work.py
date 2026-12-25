"""The governance worker's part of view-as: preparing and ending sessions."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session

from backend.models.access.view_as import AccessViewSession
from backend.modules.permissions.data_access.work import WorkItem
from backend.modules.permissions.view_as.visibility import end_session, prepare_session

logger = logging.getLogger(__name__)


def run_view_as_step(session: Session, item: WorkItem) -> dict[str, Any]:
    """Prepare or end the session the item names.

    A session that cannot be prepared is marked failed with the reason, so the
    administrator waiting on it is told instead of waiting forever.
    """
    session_id = uuid.UUID(str(item.payload["view_as_session_id"]))
    if item.payload.get("step") == "end":
        return end_session(session, session_id)
    try:
        with session.begin_nested():
            return prepare_session(session, session_id)
    except Exception:
        logger.exception("view-as session %s could not be prepared", session_id)
        row = session.get(AccessViewSession, session_id)
        if row is not None:
            row.status = "failed"
            row.error = "This view could not be prepared. Start it again, or ask for help."
            session.add(row)
        return {"view_as_session_id": str(session_id), "status": "failed"}


__all__ = ["run_view_as_step"]
