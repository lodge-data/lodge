"""Everyone whose access a change could affect, named the way the People page names them."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.access_changes.model import Person
from backend.modules.permissions.data_access.principal_facts import candidate_principals


def project_people(
    session: Session, project_id: uuid.UUID, extra: Iterable[tuple[str, str]] = ()
) -> dict[str, Person]:
    """Members, linked people and current grant holders, with name, role and admin status.

    `extra` adds people a drafted change names (a new member) before they hold anything.
    """
    wanted = sorted(set(candidate_principals(session, project_id)) | set(extra))
    users = [identifier for kind, identifier in wanted if kind == "user"]
    rows = session.execute(
        text(
            "SELECT u.id::text AS id, coalesce(u.display_name, u.email) AS name, u.email, "
            "u.is_admin, p.owner_id = u.id AS owner, "
            "(SELECT r.name FROM project_members m JOIN role_definitions r ON r.id = m.role_id "
            " WHERE m.project_id = p.id AND m.user_id = u.id) AS role, "
            "EXISTS (SELECT 1 FROM project_members m JOIN role_definitions r ON r.id = m.role_id "
            " WHERE m.project_id = p.id AND m.user_id = u.id AND r.public_label = 'admin') "
            "AS project_admin "
            "FROM users u JOIN projects p ON p.id = :project "
            "WHERE u.id::text = ANY(:ids)"
        ),
        {"project": project_id, "ids": users},
    ).mappings()
    named = {row["id"]: row for row in rows}
    guests = _names(session, "guests", [i for k, i in wanted if k == "guest"])
    services = _names(session, "service_accounts", [i for k, i in wanted if k == "service_account"])
    people: dict[str, Person] = {}
    for kind, identifier in wanted:
        if kind == "user":
            row = named.get(identifier)
            if row is None:
                continue
            role = "Owner" if row["owner"] else row["role"]
            person = Person(
                kind,
                identifier,
                row["name"],
                row["email"],
                role,
                administrator=bool(row["is_admin"] or row["owner"] or row["project_admin"]),
            )
        elif kind == "guest":
            person = Person(kind, identifier, guests.get(identifier, "Guest"), role="Guest")
        elif kind == "service_account":
            name = services.get(identifier, "Service account")
            person = Person(kind, identifier, name, role="Service account")
        else:
            continue
        people[person.ref] = person
    return people


def _names(session: Session, table: str, identifiers: list[str]) -> dict[str, str]:
    if not identifiers or not session.scalar(text("SELECT to_regclass(:t)"), {"t": table}):
        return {}
    column = "coalesce(nullif(display_name, ''), email, 'Guest')" if table == "guests" else "name"
    return {
        identifier: name
        for identifier, name in session.execute(
            text(f"SELECT id::text, {column} FROM {table} WHERE id::text = ANY(:ids)"),
            {"ids": identifiers},
        ).all()
    }
