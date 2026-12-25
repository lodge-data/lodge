"""Who a governed entity read is recorded against.

A read records its content disclosure after it has decided what to show.
Row-level security and the operation gates decide that without per-read
decision records. For a request the disclosure is recorded against a person;
for a response the read cache recomputes after the data changed there is no
person, only the system acting on the cache's behalf. Callers of a read take a
recorder, so the same computation serves both and neither can be recorded as
the other.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from fastapi import Request
from sqlmodel import Session

from backend.api.ontology.entity_read_policy import record_entity_content_disclosure
from backend.core.auth.base import AuthUser
from backend.modules.ontology.read_cache.recorder import (
    REFRESH_EVENT,
    REFRESH_REASON,
    SYSTEM_ACTOR,
    SystemReadRecorder,
)


class ReadRecorder(Protocol):
    def __call__(
        self,
        session: Session,
        *,
        surface: str,
        details: dict[str, Any],
    ) -> None: ...


class UserReadRecorder:
    """Records a read as its authenticated caller's, exactly as the routes always have."""

    def __init__(self, request: Request, user: AuthUser, project_id: uuid.UUID) -> None:
        self._request = request
        self._user = user
        self._project_id = project_id

    def __call__(
        self,
        session: Session,
        *,
        surface: str,
        details: dict[str, Any],
    ) -> None:
        record_entity_content_disclosure(
            session,
            self._request,
            self._project_id,
            self._user,
            asset_type="ontology_entities",
            asset_id=self._project_id,
            details=details,
        )


__all__ = [
    "REFRESH_EVENT",
    "REFRESH_REASON",
    "SYSTEM_ACTOR",
    "ReadRecorder",
    "SystemReadRecorder",
    "UserReadRecorder",
]
