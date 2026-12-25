"""Who an administrator views a project as, checked and named.

A subject is one of:

* ``user``: a real person, seen with their own role, groups and records;
* ``guest``: a real outside viewer of a published app;
* ``hypothetical_member``: someone who does not exist yet, given a role in the
  project and, optionally, groups, linked records and verified claims;
* ``hypothetical_guest``: an outside viewer of a published app who does not
  exist yet, given linked records and claims (parents and athletes, say).

A drafted access change is not a subject. It can change how records are
classified, which the database only learns when the change is applied, so no
session could show it exactly. The change's preview lists exactly what each
person would open instead.

Everything the subject names is checked against the project before anything
is saved, as the administrator: a linked record must be one they can open, so
a subject never reveals a name the administrator could not already read.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.access.groups import Group
from backend.models.access.guests import Guest
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User, belongs_to
from backend.models.projects.projects import Project
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.permissions.access_changes.language import joined
from backend.modules.permissions.role_definitions import (
    RoleNotAssignableError,
    require_assignable_role,
)

SubjectKind = Literal["user", "guest", "hypothetical_member", "hypothetical_guest"]
_HYPOTHETICAL = ("hypothetical_member", "hypothetical_guest")
# A guest reads only through a published app, so it is always viewed through one.
_THROUGH_APP = ("guest", "hypothetical_guest")
MAX_LINKED = 50
MAX_CLAIMS = 20


class SubjectError(ValueError):
    """A subject that does not describe someone who could view this project."""


@dataclass(frozen=True)
class Subject:
    kind: SubjectKind
    subject_id: str | None = None
    role_id: uuid.UUID | None = None
    entity_ids: tuple[uuid.UUID, ...] = ()
    group_ids: tuple[uuid.UUID, ...] = ()
    claims: dict[str, Any] = field(default_factory=dict)
    publication_id: uuid.UUID | None = None

    @property
    def hypothetical(self) -> bool:
        return self.kind in _HYPOTHETICAL

    @property
    def through_app(self) -> bool:
        return self.kind in _THROUGH_APP

    def columns(self) -> dict[str, Any]:
        """The shared subject columns of a session or persona row."""
        return {
            "subject_kind": self.kind,
            "subject_id": self.subject_id,
            "role_id": self.role_id,
            "entity_ids": [str(value) for value in self.entity_ids],
            "group_ids": [str(value) for value in self.group_ids],
            "claims": dict(self.claims),
            "publication_id": self.publication_id,
        }

    def as_json(self) -> dict[str, Any]:
        return {
            **self.columns(),
            "role_id": str(self.role_id) if self.role_id else None,
            "publication_id": str(self.publication_id) if self.publication_id else None,
        }

    @classmethod
    def of(cls, row: Any) -> Subject:
        """The subject a session or persona row stores."""
        return cls(
            kind=row.subject_kind,
            subject_id=row.subject_id,
            role_id=row.role_id,
            entity_ids=tuple(uuid.UUID(value) for value in row.entity_ids or ()),
            group_ids=tuple(uuid.UUID(value) for value in row.group_ids or ()),
            claims=dict(row.claims or {}),
            publication_id=row.publication_id,
        )


def _uuid(value: str | None, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise SubjectError(f"{what} is not a valid id.") from exc


def _user(session: Session, project: Project, subject_id: str | None) -> User:
    user = session.get(User, _uuid(subject_id, "The person"))
    if (
        user is None
        or not user.is_active
        # An untenanted project's people are untenanted too, never another tenant's.
        or not belongs_to(session, user, project.tenant_id)
    ):
        raise SubjectError("That person is not an active member of this organization.")
    return user


def _guest(session: Session, project: Project, subject_id: str | None) -> Guest:
    guest = session.get(Guest, _uuid(subject_id, "The guest"))
    if guest is None or guest.tenant_id != project.tenant_id:
        raise SubjectError("That guest does not belong to this organization.")
    return guest


def _publication(session: Session, project: Project, subject: Subject) -> str | None:
    if subject.publication_id is None:
        if subject.through_app:
            raise SubjectError("Pick the published app this viewer reads through.")
        return None
    publication = session.get(PublicAppPublication, subject.publication_id)
    if publication is None or publication.project_id != project.id or publication.revoked_at:
        raise SubjectError("That app is not published from this project.")
    return publication.display_name


def _role(session: Session, project: Project, subject: Subject) -> RoleDefinition | None:
    if subject.kind != "hypothetical_member":
        if subject.role_id is not None or subject.group_ids:
            raise SubjectError("Only a hypothetical member is given a role or groups.")
        return None
    if subject.role_id is None:
        raise SubjectError("Pick the role this hypothetical person would have.")
    try:
        return require_assignable_role(
            session, subject.role_id, tenant_id=project.tenant_id, project_id=project.id
        )
    except RoleNotAssignableError as exc:
        raise SubjectError("That role cannot be given in this project.") from exc


def _groups(session: Session, project: Project, subject: Subject) -> list[str]:
    if not subject.group_ids:
        return []
    rows = session.scalars(
        select(Group).where(
            col(Group.id).in_(list(subject.group_ids)), Group.tenant_id == project.tenant_id
        )
    ).all()
    if len(rows) != len(set(subject.group_ids)):
        raise SubjectError("A group does not belong to this organization.")
    return sorted(group.name for group in rows)


def _linked_names(
    session: Session, project: Project, entity_ids: tuple[uuid.UUID, ...]
) -> tuple[list[tuple[uuid.UUID, str]], int]:
    """The linked records the caller can open, by name, and how many they cannot."""
    if len(entity_ids) > MAX_LINKED:
        raise SubjectError(f"Link at most {MAX_LINKED} records.")
    if not entity_ids:
        return [], 0
    names = {
        identifier: name
        for identifier, name in session.execute(
            text(
                "SELECT id, canonical_name FROM entities WHERE project_id = :project "
                "AND id = ANY(:ids) AND archived_at IS NULL"
            ),
            {"project": project.id, "ids": list(entity_ids)},
        ).all()
    }
    hidden = len(set(entity_ids)) - len(names)
    opened = [entity_id for entity_id in dict.fromkeys(entity_ids) if entity_id in names]
    return [(entity_id, names[entity_id]) for entity_id in opened], hidden


def _claims(subject: Subject) -> None:
    if subject.claims and not subject.hypothetical:
        raise SubjectError("Only a hypothetical person is given claims.")
    if len(subject.claims) > MAX_CLAIMS:
        raise SubjectError(f"Give at most {MAX_CLAIMS} claims.")
    for key, value in subject.claims.items():
        if not isinstance(key, str) or not key or len(key) > 100:
            raise SubjectError("Each claim needs a short name.")
        if not isinstance(value, (str, int, float, bool)) or len(str(value)) > 300:
            raise SubjectError(f"The claim {key!r} must be a short text, number or yes/no.")


class Description(NamedTuple):
    """How a subject is named on screen, and the names of its linked records."""

    label: str
    linked: list[tuple[uuid.UUID, str]]


def describe(
    session: Session, project: Project, subject: Subject, *, reading: bool = False
) -> Description:
    """Check ``subject`` against ``project`` and return how it is named on screen.

    ``reading`` names it to someone reading a saved session, who sees the names
    of only the linked records they can open. Raises :class:`SubjectError`
    naming the first problem.
    """
    app = _publication(session, project, subject)
    role = _role(session, project, subject)
    groups = _groups(session, project, subject)
    _claims(subject)
    if subject.entity_ids and not subject.hypothetical:
        raise SubjectError("Only a hypothetical person is given linked records.")
    linked, hidden = _linked_names(session, project, subject.entity_ids)
    # Choosing records requires opening every one. Reading a saved choice only
    # counts the ones the reader cannot open.
    if hidden and not reading:
        raise SubjectError("A linked record is not one you can open in this project.")
    records = [name for _, name in linked]
    if hidden:
        records.append(f"{hidden} record{'s' if hidden > 1 else ''} you cannot open")
    if subject.kind == "user":
        user = _user(session, project, subject.subject_id)
        label = user.display_name or user.email
    elif subject.kind == "guest":
        guest = _guest(session, project, subject.subject_id)
        # An invited guest is shown as their first sign-in will leave them.
        state = "guest, not signed in yet" if guest.status == "invited" else "guest"
        label = f"{guest.display_name or guest.email or 'A guest'} ({state})"
    else:
        if subject.subject_id is not None:
            raise SubjectError("A hypothetical person has no id of their own.")
        noun = role.name.lower() if role is not None else "guest"
        who = f"{'An' if noun.startswith(tuple('aeiou')) else 'A'} {noun}"
        parts = [who]
        if records:
            parts.append(f"linked to {joined(records)}")
        if groups:
            parts.append(f"in {joined(groups)}")
        label = " ".join(parts)
    return Description(
        f"{label}, in {app}" if app is not None else label,
        linked,
    )


__all__ = ["Description", "Subject", "SubjectError", "describe"]
