"""FERPA disclosure-logging hook.

FERPA (20 U.S.C. §1232g, the Family Educational Rights and Privacy
Act) governs disclosure of student education records. The
distinctive requirement — separate from "only authorized people
can read" — is §1232g(b)(4): the institution must maintain a
record of EACH request for access to (and each disclosure of)
personally identifiable information from a student's record,
and must make that log available to parents / eligible students
on demand.

Design:

- **FERPA is opt-in.** ``Project.ferpa_protected=False`` is the
  default. Projects involving student research set the flag;
  other projects are unaffected.

- **Authorization is unchanged.** The existing
  ``verify_project_access`` / project_member check covers the
  "legitimate educational interest" analog in the FERPA world.
  This module does NOT gate access — ``verify_project_access``
  still decides who gets in.

- **Disclosure logging is the full feature.** Every read of a
  FERPA-protected document or chunk emits a ``ferpa.disclosure``
  hash-chained audit event carrying the caller, the
  asset, and the wall-clock moment. That event stream IS the
  FERPA access log.

- **Search / RAG emits one event per query**, not one per hit —
  a search session is a single disclosure in §1232g(b)(4)
  terms, not a disclosure per matched chunk. The event payload
  carries the query text (truncated) + matched-doc count so the
  log is still actionable without exploding cardinality on
  broad searches.

- **Logging is fail-closed.** A protected disclosure without a
  durable audit row is not a valid FERPA access-log entry, so the
  caller receives the audit failure instead of an unrecorded read.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session

from backend.models.projects.projects import Project


def is_ferpa_protected(session: Session, project_id: uuid.UUID) -> bool:
    """Return True if the project is FERPA-flagged. ``None`` /
    missing rows return False — unknown projects are not
    disclosure-logged; the caller's access check is the authority
    on whether the project exists."""
    project = session.get(Project, project_id)
    if project is None:
        return False
    return bool(getattr(project, "ferpa_protected", False))


def record_disclosure(
    session: Session,
    *,
    project_id: uuid.UUID,
    actor: Any = None,
    user_id: Optional[uuid.UUID] = None,
    asset_type: str,
    asset_id: Optional[uuid.UUID] = None,
    details: Optional[dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> None:
    """Emit a ``ferpa.disclosure`` event if the project is
    FERPA-protected. No-op on unprotected projects.

    Accepts either ``actor`` (``AuthUser`` from HTTP endpoints) or
    ``user_id`` (raw UUID from agent-tool call sites that don't
    have the full auth envelope). At least one must be provided.

    Fail-closed on write errors for protected projects. A FERPA
    disclosure without a durable audit row is not a valid disclosure
    record.
    """
    if not is_ferpa_protected(session, project_id):
        return
    # Imported lazily to avoid a top-level cycle (audit_log module
    # itself imports from backend.models.projects.projects at init time on
    # some code paths).
    from backend.core.auth.base import AuthUser
    from backend.core.ops.audit_log import record_event
    from backend.models.access.users import User

    # If only ``user_id`` was supplied, synthesize a lightweight
    # AuthUser from the DB row so record_event has the actor
    # email + is_admin flag it expects.
    if actor is None and user_id is not None:
        user_row = session.get(User, user_id)
        if user_row is not None:
            actor = AuthUser(
                user_id=str(user_row.id),
                email=user_row.email,
                display_name=user_row.display_name,
                is_admin=user_row.is_admin,
            )

    payload: dict[str, Any] = {
        "asset_type": asset_type,
        "project_id": str(project_id),
    }
    if asset_id is not None:
        payload["asset_id"] = str(asset_id)
    if details:
        payload.update(details)

    record_event(
        session=session,
        event_type="ferpa.disclosure",
        actor=actor,
        target_type=asset_type,
        target_id=str(asset_id) if asset_id else str(project_id),
        ip_address=ip_address,
        user_agent=user_agent,
        details=payload,
        required=True,
    )


__all__ = ["is_ferpa_protected", "record_disclosure"]
