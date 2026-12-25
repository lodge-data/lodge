"""Audited recomputation of caller-invariant responses without a user principal."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ops.audit_log import record_event

#: The actor of a recomputation nobody asked for. Not a user: it holds no clearances,
#: so it recomputes only responses the read fence proves caller-invariant.
SYSTEM_ACTOR = "system:read-cache"
REFRESH_REASON = "read cache refresh"
REFRESH_EVENT = "ontology.read_cache.refresh"


class SystemReadRecorder:
    """Records a cache recomputation against the system actor, with its reason."""

    def __init__(self, project_id: uuid.UUID) -> None:
        self._project_id = project_id

    def __call__(
        self,
        session: Session,
        *,
        surface: str,
        details: dict[str, Any],
    ) -> None:
        record_event(
            session=session,
            event_type=REFRESH_EVENT,
            actor_email=SYSTEM_ACTOR,
            target_type="project",
            target_id=str(self._project_id),
            details={"reason": REFRESH_REASON, "surface": surface, **details},
            required=True,
        )
