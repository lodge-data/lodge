"""Start, resolve, end and audit view-as sessions.

A session is started by a person with access administration authority in the
project and is theirs alone: its secret is handed to their browser once, only
its hash is stored, and a request presenting it must be signed in as the same
person. A session is ready once the governance worker has written its
visibility under the session's own id. Every request made in a session is recorded, including a
refused write.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlmodel import Session, col, select

from backend.core.auth.tokens import token_hash
from backend.models.access.users import User, belongs_to
from backend.models.access.view_as import AccessViewEvent, AccessViewSession
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access import work
from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities
from backend.modules.permissions.view_as.subjects import Subject, SubjectError, describe

SESSION_LENGTH = timedelta(hours=2)
HEADER = "X-Lodge-View-As"
# A browser-native read (an image, file link or event stream) cannot send the
# header, so it names the session here instead: never the secret, and honoured
# only on a read signed in as the administrator who started the session.
QUERY = "view_as"
# What starting a session requires, held again on every request it serves.
ADMINISTER = "access.rules.write"
_PATH_LIMIT = 500


class SessionUnavailable(Exception):
    """A presented session that cannot be used, with the reason a person reads."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 403,
        row: AccessViewSession | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        # The session presented, when there is one, so the refusal is recorded on it.
        self.row = row


@dataclass(frozen=True)
class Started:
    row: AccessViewSession
    token: str
    # The governance step that prepares the session's visibility.
    job_id: uuid.UUID


def start(
    session: Session,
    project: Project,
    admin_user_id: uuid.UUID,
    subject: Subject,
    *,
    persona_id: uuid.UUID | None = None,
) -> Started:
    """Open a session viewing ``project`` as ``subject``. The caller commits.

    Raises ``SubjectError`` when the subject does not fit the project.
    """
    label = describe(session, project, subject).label
    token = secrets.token_urlsafe(32)
    row = AccessViewSession(
        tenant_id=project.tenant_id,
        project_id=project.id,
        admin_user_id=admin_user_id,
        persona_id=persona_id,
        label=label[:300],
        token_hash=token_hash(token),
        status="preparing",
        expires_at=utcnow() + SESSION_LENGTH,
        **subject.columns(),
    )
    session.add(row)
    session.flush()
    job_id = work.enqueue_job(
        session,
        project.id,
        "check_access",
        {"view_as_session_id": str(row.id), "step": "prepare"},
        admin_user_id,
    )
    row.job_id = job_id
    session.add(row)
    return Started(row, token, job_id)


def end(session: Session, row: AccessViewSession) -> None:
    """Close a session. Its visibility rows are removed by the worker."""
    if row.ended_at is not None:
        return
    row.ended_at = utcnow()
    row.status = "ended"
    session.add(row)
    work.enqueue_job(
        session,
        row.project_id,
        "check_access",
        {"view_as_session_id": str(row.id), "step": "end"},
        row.admin_user_id,
    )


def resolve(session: Session, token: str, admin_user_id: uuid.UUID | None) -> AccessViewSession:
    """The usable session ``token`` opens, for the person who started it.

    ``admin_user_id`` is ``None`` only on a published app's routes, where the
    secret alone stands for the administrator: it was handed to their browser
    once and never leaves it.
    """
    row = session.exec(
        select(AccessViewSession).where(col(AccessViewSession.token_hash) == token_hash(token))
    ).first()
    return _usable(session, row, admin_user_id)


def resolve_marked(
    session: Session, session_id: str, admin_user_id: uuid.UUID
) -> AccessViewSession:
    """The usable session a browser-native read names, for the person who started it."""
    try:
        row = session.get(AccessViewSession, uuid.UUID(session_id))
    except ValueError:
        row = None
    return _usable(session, row, admin_user_id)


def _usable(
    session: Session, row: AccessViewSession | None, admin_user_id: uuid.UUID | None
) -> AccessViewSession:
    if row is None or (admin_user_id is not None and row.admin_user_id != admin_user_id):
        raise SessionUnavailable("This view-as session is not yours or no longer exists.", row=row)
    if row.ended_at is not None or row.expires_at <= utcnow():
        raise SessionUnavailable(
            "This view-as session has ended. Start it again.", status_code=410, row=row
        )
    if row.status == "preparing":
        raise SessionUnavailable(
            "This view-as session is still being prepared. Try again in a moment.",
            status_code=409,
            row=row,
        )
    if row.status != "ready":
        raise SessionUnavailable(
            row.error or "This view-as session could not be prepared.", row=row
        )
    if not _still_administers(session, row):
        raise SessionUnavailable(
            "You no longer administer access in this organization, so this view-as session "
            "has ended.",
            row=row,
        )
    return row


def _still_administers(session: Session, row: AccessViewSession) -> bool:
    """Whether the person who started ``row`` could still start it.

    Checked on every request, so a deactivated or demoted administrator's
    session stops at once instead of running out its two hours, including on a
    published app's routes, where the secret alone stands for them.
    """
    admin = session.get(User, row.admin_user_id)
    if admin is None or not admin.is_active:
        return False
    if admin.is_admin and admin.tenant_id is None:
        return True
    if not belongs_to(session, admin, row.tenant_id):
        return False
    if admin.is_admin and admin.tenant_id == row.tenant_id:
        return True
    return ADMINISTER in resolve_tenant_capabilities(
        session, tenant_id=row.tenant_id, user_id=admin.id
    )


def record(
    session: Session,
    row: AccessViewSession,
    method: str,
    path: str,
    *,
    refused: bool = False,
    detail: dict[str, Any] | None = None,
) -> None:
    session.add(
        AccessViewEvent(
            tenant_id=row.tenant_id,
            session_id=row.id,
            project_id=row.project_id,
            method=method[:8],
            path=path[:_PATH_LIMIT],
            refused=refused,
            detail=detail or {},
        )
    )


def reader_label(session: Session, project: Project, row: AccessViewSession) -> str:
    """How ``row``'s subject is named to whoever reads it.

    The stored label names linked records as the administrator who started the
    session could open them; any reader sees only the names they can open.
    """
    if not row.entity_ids:
        return row.label
    try:
        return describe(session, project, Subject.of(row), reading=True).label
    except SubjectError:
        return "A viewer this project can no longer describe"


def as_json(
    row: AccessViewSession, *, label: str | None = None, events: int | None = None
) -> dict[str, Any]:
    subject = Subject.of(row)
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "label": row.label if label is None else label,
        "status": row.status,
        "error": row.error,
        "withheld": row.withheld,
        "admin_user_id": str(row.admin_user_id),
        "persona_id": str(row.persona_id) if row.persona_id else None,
        "subject": subject.as_json(),
        "started_at": row.started_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "ended_at": row.ended_at.isoformat() if row.ended_at else None,
        **({"requests": events} if events is not None else {}),
    }


__all__ = [
    "ADMINISTER",
    "HEADER",
    "QUERY",
    "SESSION_LENGTH",
    "SessionUnavailable",
    "Started",
    "as_json",
    "end",
    "reader_label",
    "record",
    "resolve",
    "resolve_marked",
    "start",
]
