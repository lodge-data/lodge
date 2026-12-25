"""Saved personas: the people a project's administrators view the project as.

A persona is a named subject (a real person, a guest, or a hypothetical one)
kept per project so administrators switch between them in one click and
compare what each can open. Saving checks the subject exactly as starting a
session does.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, func, select

from backend.models.access.view_as import AccessPersona
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.permissions.view_as.subjects import Subject, SubjectError, describe

MAX_PERSONAS = 50


class PersonaConflict(ValueError):
    """A persona name already used in the project, or too many personas."""


def _check_name(session: Session, project: Project, name: str, persona_id: uuid.UUID | None) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise SubjectError("Give the persona a name.")
    clash = session.exec(
        select(AccessPersona.id).where(
            AccessPersona.project_id == project.id, AccessPersona.name == cleaned
        )
    ).first()
    if clash is not None and clash != persona_id:
        raise PersonaConflict(f"A persona named {cleaned!r} already exists in this project.")
    return cleaned


def list_personas(session: Session, project: Project) -> list[AccessPersona]:
    return list(
        session.exec(
            select(AccessPersona)
            .where(AccessPersona.project_id == project.id)
            .order_by(col(AccessPersona.name))
        ).all()
    )


def get_persona(session: Session, project: Project, persona_id: uuid.UUID) -> AccessPersona | None:
    row = session.get(AccessPersona, persona_id)
    return row if row is not None and row.project_id == project.id else None


def create(
    session: Session, project: Project, admin_user_id: uuid.UUID, name: str, subject: Subject
) -> AccessPersona:
    """Save a persona. Raises ``SubjectError`` or ``PersonaConflict``. The caller commits."""
    cleaned = _check_name(session, project, name, None)
    saved = session.exec(
        select(func.count())
        .select_from(AccessPersona)
        .where(AccessPersona.project_id == project.id)
    ).one()
    if saved >= MAX_PERSONAS:
        raise PersonaConflict(f"A project keeps at most {MAX_PERSONAS} personas.")
    describe(session, project, subject)
    row = AccessPersona(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=cleaned,
        created_by_user_id=admin_user_id,
        **subject.columns(),
    )
    session.add(row)
    session.flush()
    return row


def update(
    session: Session, project: Project, row: AccessPersona, name: str, subject: Subject
) -> AccessPersona:
    """Rename a persona or change who it is. The caller commits."""
    row.name = _check_name(session, project, name, row.id)
    describe(session, project, subject)
    for column, value in subject.columns().items():
        setattr(row, column, value)
    row.updated_at = utcnow()
    session.add(row)
    session.flush()
    return row


def as_json(session: Session, project: Project, row: AccessPersona) -> dict[str, Any]:
    """The persona, how it is named today, and why it can no longer be used, if so."""
    subject = Subject.of(row)
    try:
        described, problem = describe(session, project, subject), None
        label = described.label
        linked = [{"id": str(entity_id), "name": name} for entity_id, name in described.linked]
    except SubjectError as exc:
        label, problem, linked = row.name, str(exc), []
    return {
        "id": str(row.id),
        "name": row.name,
        "label": label,
        "problem": problem,
        "linked_records": linked,
        "subject": subject.as_json(),
        "expectations": row.expectations,
        "updated_at": row.updated_at.isoformat(),
    }


__all__ = [
    "MAX_PERSONAS",
    "PersonaConflict",
    "as_json",
    "create",
    "get_persona",
    "list_personas",
    "update",
]
