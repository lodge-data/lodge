"""Appoint and remove the holders of authority over a dimension or key."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.authority import (
    Action,
    Actor,
    AuthorityRequired,
    Need,
    require,
)
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)
from backend.modules.permissions.data_access.dimension_names import dimension_in_project
from backend.modules.permissions.data_access.vocabulary import VocabularyError, VocabularyNotFound

_HOLDER_TABLES = {
    "user": "SELECT 1 FROM users u JOIN projects p ON p.id = :project "
    "WHERE u.id = :holder AND u.is_active AND "
    "((u.tenant_id IS NULL AND p.tenant_id IS NULL) OR EXISTS "
    "(SELECT 1 FROM tenant_memberships tm WHERE tm.user_id=u.id AND "
    "tm.tenant_id=p.tenant_id AND tm.is_active) OR "
    "(u.id=:actor AND u.tenant_id IS NULL AND u.is_admin))",
    "group": "SELECT 1 FROM groups g JOIN projects p ON p.id = :project "
    "WHERE g.id = :holder AND g.tenant_id IS NOT DISTINCT FROM p.tenant_id",
    "role": "SELECT 1 FROM role_definitions r JOIN projects p ON p.id = :project "
    "WHERE r.id = :holder AND (r.tenant_id IS NOT DISTINCT FROM p.tenant_id OR r.tenant_id IS "
    "NULL) AND (r.project_id IS NULL OR r.project_id=:project)",
}


def list_authorities(session: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT a.id, a.dimension_id, a.key_id, a.holder_kind, a.holder_id, a.may_grant, "
            "a.may_assign, a.may_remove, coalesce(u.display_name, g.name, r.name) "
            "FROM access_key_authorities a "
            "LEFT JOIN users u ON a.holder_kind = 'user' AND u.id = a.holder_id "
            "LEFT JOIN groups g ON a.holder_kind = 'group' AND g.id = a.holder_id "
            "LEFT JOIN role_definitions r ON a.holder_kind = 'role' AND r.id = a.holder_id "
            "WHERE a.project_id = :project ORDER BY a.created_at"
        ),
        {"project": project_id},
    )
    return [
        {
            "id": row[0],
            "dimension_id": row[1],
            "key_id": row[2],
            "holder_kind": row[3],
            "holder_id": row[4],
            "may_grant": row[5],
            "may_assign": row[6],
            "may_remove": row[7],
            "holder_name": row[8],
        }
        for row in rows
    ]


def set_authority(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    *,
    dimension_id: uuid.UUID,
    key_id: uuid.UUID | None,
    holder_kind: str,
    holder_id: uuid.UUID,
    may_grant: bool,
    may_assign: bool,
    may_remove: bool,
) -> uuid.UUID:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project_id},
    )
    if not (may_grant or may_assign or may_remove):
        raise VocabularyError("Choose at least one thing this holder may do")
    if not session.execute(
        text(
            f"SELECT 1 FROM access_dimensions WHERE id = :d AND {dimension_in_project('id', ':p')}"
        ),
        {"d": dimension_id, "p": project_id},
    ).scalar():
        raise VocabularyNotFound("dimension not found")
    if (
        key_id is not None
        and not session.execute(
            text("SELECT 1 FROM access_keys WHERE id = :k AND dimension_id = :d"),
            {"k": key_id, "d": dimension_id},
        ).scalar()
    ):
        raise VocabularyNotFound("key not found")
    if not session.execute(
        text(_HOLDER_TABLES[holder_kind]),
        {"project": project_id, "holder": holder_id, "actor": actor.user_id},
    ).scalar():
        raise VocabularyNotFound(f"{holder_kind} not found")
    delegated = {
        Need(action, dimension_id, key_id)
        for action, enabled in (
            (Action.GRANT, may_grant),
            (Action.ASSIGN, may_assign),
            (Action.REMOVE, may_remove),
        )
        if enabled
    }
    try:
        require(session, project_id, actor, delegated)
    except AuthorityRequired:
        # An administrator can appoint the first authority before a new marking
        # is used. An active seal cannot be taken over through this bootstrap.
        unused = not session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM access_key_authorities WHERE dimension_id=:d) OR "
                "EXISTS (SELECT 1 FROM access_tuples WHERE "
                "lodge_access_in_scope(tenant_id, project_id, :p) AND ("
                "position(CAST(:d AS text) in scope_requirements::text)>0 OR markings && "
                "ARRAY(SELECT id FROM access_keys WHERE dimension_id=:d)))"
            ),
            {"d": dimension_id, "p": project_id},
        ).scalar_one()
        if not actor.administrator or not unused:
            raise
    authorize_configuration_write(
        session, project_id, actor.user_id, operation="authorities", targets=[str(dimension_id)]
    )
    return session.execute(
        text(
            "INSERT INTO access_key_authorities(tenant_id, project_id, dimension_id, key_id, "
            "holder_kind, holder_id, may_grant, may_assign, may_remove, created_by) "
            "SELECT tenant_id, id, :d, :k, :kind, :holder, :g, :a, :r, :by FROM projects "
            "WHERE id = :project ON CONFLICT "
            "(project_id, dimension_id, key_id, holder_kind, holder_id) "
            "DO UPDATE SET may_grant = EXCLUDED.may_grant, may_assign = EXCLUDED.may_assign, "
            "may_remove = EXCLUDED.may_remove RETURNING id"
        ),
        {
            "d": dimension_id,
            "k": key_id,
            "kind": holder_kind,
            "holder": holder_id,
            "g": may_grant,
            "a": may_assign,
            "r": may_remove,
            "by": actor.user_id,
            "project": project_id,
        },
    ).scalar_one()


def remove_authority(
    session: Session, project_id: uuid.UUID, actor: Actor, authority_id: uuid.UUID
) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project_id},
    )
    current = session.execute(
        text(
            "SELECT dimension_id,key_id,may_grant,may_assign,may_remove "
            "FROM access_key_authorities WHERE id=:id AND project_id=:p"
        ),
        {"id": authority_id, "p": project_id},
    ).one_or_none()
    if current is None:
        raise VocabularyNotFound("authority not found")
    require(
        session,
        project_id,
        actor,
        {
            Need(action, current.dimension_id, current.key_id)
            for action, enabled in (
                (Action.GRANT, current.may_grant),
                (Action.ASSIGN, current.may_assign),
                (Action.REMOVE, current.may_remove),
            )
            if enabled
        },
    )
    authorize_configuration_write(
        session,
        project_id,
        actor.user_id,
        operation="authorities",
        targets=[str(current.dimension_id)],
    )
    removed = session.execute(
        text(
            "DELETE FROM access_key_authorities WHERE id = :id AND "
            "project_id = :project RETURNING id"
        ),
        {"id": authority_id, "project": project_id},
    ).scalar_one_or_none()
    if removed is None:
        raise VocabularyNotFound("authority not found")
