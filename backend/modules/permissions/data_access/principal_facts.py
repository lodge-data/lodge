"""What a grant rule needs to know about one principal in one project."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import ProjectAuthz, resolve_project_authz
from backend.models.access.users import User
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import PrincipalFacts, Record
from backend.modules.permissions.data_access.record_source import records_by_id

_ROLES_SQL = """
WITH scope AS (SELECT p.tenant_id FROM projects p JOIN users u ON u.id=:user
    WHERE p.id=:project AND u.is_active AND ((u.is_admin AND u.tenant_id IS NULL)
    OR (u.tenant_id IS NULL AND p.tenant_id IS NULL)
    OR EXISTS (SELECT 1 FROM tenant_memberships tm WHERE tm.user_id=u.id
        AND tm.tenant_id=p.tenant_id AND tm.is_active))), held AS (
    SELECT role_id FROM project_members WHERE project_id=:project AND user_id=:user
    UNION SELECT pg.role_id FROM project_group_members pg
        JOIN group_members gm ON gm.group_id=pg.group_id
        JOIN groups g ON g.id=gm.group_id, scope
        WHERE pg.project_id=:project AND gm.user_id=:user
          AND g.tenant_id IS NOT DISTINCT FROM scope.tenant_id
          AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM scope.tenant_id)
    UNION SELECT role_id FROM tenant_role_grants t, scope WHERE t.user_id=:user
        AND t.tenant_id IS NOT DISTINCT FROM scope.tenant_id
    UNION SELECT trg.role_id FROM tenant_role_grants trg
        JOIN group_members gm ON gm.group_id=trg.group_id
        JOIN groups g ON g.id=gm.group_id, scope WHERE gm.user_id=:user
          AND trg.tenant_id IS NOT DISTINCT FROM scope.tenant_id
          AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM scope.tenant_id)
          AND g.tenant_id IS NOT DISTINCT FROM scope.tenant_id
    -- A project's owner holds no member row; authorization treats them as its
    -- administrator, so a grant to the Admin role reaches them too.
    UNION SELECT r.id FROM role_definitions r JOIN projects p ON p.id=:project, scope
        WHERE p.owner_id=:user AND r.builtin AND r.key='admin' AND r.scope='project'
          AND r.project_id IS NULL
)
SELECT r.id FROM role_definitions r JOIN held h ON h.role_id=r.id, scope
WHERE (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM scope.tenant_id)
  AND (r.project_id IS NULL OR r.project_id=:project)
"""


def _user_id(principal_kind: str, principal_id: str) -> uuid.UUID | None:
    if principal_kind != "user":
        return None
    try:
        return uuid.UUID(principal_id)
    except ValueError:
        return None


def user_roles(session: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
    return frozenset(
        session.execute(text(_ROLES_SQL), {"project": project_id, "user": user_id}).scalars()
    )


def user_groups(
    session: Session, project_id: uuid.UUID, user_id: uuid.UUID
) -> frozenset[uuid.UUID]:
    return frozenset(
        session.execute(
            text(
                "SELECT gm.group_id FROM group_members gm JOIN groups g ON g.id=gm.group_id "
                "JOIN projects p ON p.id=:p WHERE gm.user_id=:user "
                "AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM p.tenant_id) "
                "AND g.tenant_id IS NOT DISTINCT FROM p.tenant_id"
            ),
            {"p": project_id, "user": user_id},
        ).scalars()
    )


def principal_is_active(
    session: Session, project_id: uuid.UUID, kind: str, principal_id: str
) -> bool:
    """Resolve the actual current recipient inside this project's organization."""
    tables = {
        "user": (
            "users",
            "is_active",
            "(a.tenant_id IS NULL AND (p.tenant_id IS NULL OR a.is_admin)) OR EXISTS "
            "(SELECT 1 FROM tenant_memberships tm WHERE tm.user_id=a.id "
            "AND tm.tenant_id=p.tenant_id AND tm.is_active)",
        ),
        "guest": ("guests", "status='active'", ""),
        "service_account": ("service_accounts", "deactivated_at IS NULL", ""),
    }
    try:
        identifier = uuid.UUID(principal_id)
        table, active, scope = tables[kind]
    except (ValueError, KeyError):
        return False
    if not session.scalar(text("SELECT to_regclass(:t)"), {"t": table}):
        return False
    return bool(
        session.scalar(
            text(
                f"SELECT EXISTS (SELECT 1 FROM {table} a JOIN projects p ON p.id=:p "
                f"WHERE a.id=:id AND {active} AND "
                f"({scope or 'a.tenant_id IS NOT DISTINCT FROM p.tenant_id'}))"
            ),
            {"p": project_id, "id": identifier},
        )
    )


def verified_claims(session: Session, principal_kind: str, principal_id: str) -> dict:
    """All verified claims, later sign-ins overriding earlier ones key by key."""
    claims: dict = {}
    rows = session.execute(
        text(
            "SELECT claims FROM principal_verified_claims WHERE principal_kind = :kind "
            "AND principal_id = :id ORDER BY verified_at"
        ),
        {"kind": principal_kind, "id": principal_id},
    )
    for (value,) in rows:
        claims.update(value)
    return claims


def linked_records(
    session: Session, project_id: uuid.UUID, principal_kind: str, principal_id: str
) -> tuple[Record, ...]:
    ids = list(
        session.execute(
            text(
                "SELECT entity_id FROM access_principal_links WHERE project_id = :project "
                "AND principal_kind = :kind AND principal_id = :id ORDER BY entity_id"
            ),
            {"project": project_id, "kind": principal_kind, "id": principal_id},
        ).scalars()
    )
    return tuple(records_by_id(session, project_id, AssetKind.ENTITY, ids))


def project_authority(
    session: Session, project_id: uuid.UUID, user_id: uuid.UUID | None
) -> ProjectAuthz | None:
    """Resolve current rows without reusing a request's ORM or authority cache."""
    if user_id is None:
        return None
    session.flush()
    # Share the caller's transaction and its project fence, with a fresh identity
    # map. Closing this read-only session cannot roll back the caller's work.
    with (
        Session(session.connection(), join_transaction_mode="rollback_only") as current,
        authz_memo_scope(),
    ):
        user = current.get(User, user_id)
        if user is None or not user.is_active:
            return None
        return resolve_project_authz(current, project_id, user)


def authority_facts(
    authority: ProjectAuthz | None,
) -> tuple[frozenset[uuid.UUID], frozenset[str]]:
    """The project roles and capabilities a grant selector can name, or none without access."""
    if authority is None:
        return frozenset(), frozenset()
    return frozenset(authority.role_ids), authority.capabilities


def principal_facts(
    session: Session,
    project_id: uuid.UUID,
    principal_kind: str,
    principal_id: str,
    *,
    include_project_authority: bool = True,
) -> PrincipalFacts:
    user_id = _user_id(principal_kind, principal_id)
    project_roles, capabilities = authority_facts(
        project_authority(session, project_id, user_id) if include_project_authority else None
    )
    return PrincipalFacts(
        kind=principal_kind,
        principal_id=principal_id,
        roles=user_roles(session, project_id, user_id) if user_id else frozenset(),
        groups=user_groups(session, project_id, user_id) if user_id else frozenset(),
        verified_claims=verified_claims(session, principal_kind, principal_id),
        linked_records=linked_records(session, project_id, principal_kind, principal_id),
        project_roles=project_roles,
        capabilities=capabilities,
    )


def candidate_principals(session: Session, project_id: uuid.UUID) -> list[tuple[str, str]]:
    """Everyone a grant rule could give keys to in this project.

    An administrator of another tenant is not one of them: only platform
    administrators, who belong to no tenant, reach every tenant's projects.
    """
    rows = session.execute(
        text(
            """
            WITH scope AS (SELECT tenant_id FROM projects WHERE id = :project),
            wanted(kind,principal) AS (
            SELECT 'user', owner_id::text FROM projects WHERE id=:project
            UNION SELECT 'user', id::text FROM users WHERE is_active AND is_admin
            UNION SELECT 'user', user_id::text FROM project_members WHERE project_id = :project
            UNION SELECT 'user', gm.user_id::text FROM project_group_members pg
                JOIN group_members gm ON gm.group_id = pg.group_id WHERE pg.project_id = :project
            UNION SELECT 'user', t.user_id::text FROM tenant_role_grants t, scope
                WHERE t.user_id IS NOT NULL AND t.tenant_id IS NOT DISTINCT FROM scope.tenant_id
            UNION SELECT 'user', gm.user_id::text FROM tenant_role_grants trg
                JOIN group_members gm ON gm.group_id = trg.group_id, scope
                WHERE trg.tenant_id IS NOT DISTINCT FROM scope.tenant_id
            UNION SELECT principal_kind, principal_id FROM access_principal_links
                WHERE project_id = :project
            UNION SELECT c.principal_kind, c.principal_id FROM principal_verified_claims c, scope
                WHERE c.tenant_id IS NOT DISTINCT FROM scope.tenant_id
            UNION SELECT principal_kind, principal_id FROM access_principal_grants
                WHERE project_id = :project
            UNION SELECT definition->'selector'->>'principal_kind',
                definition->'selector'->>'principal_id'
                FROM access_rules WHERE project_id=:project AND kind='grant' AND enabled
                AND definition->'selector'->>'source'='direct'
            ) SELECT DISTINCT w.* FROM wanted w LEFT JOIN users u ON w.kind='user' AND
            u.id::text=w.principal, scope
            WHERE w.kind<>'user' OR (u.is_active AND ((u.is_admin AND u.tenant_id IS NULL)
            OR (u.tenant_id IS NULL AND scope.tenant_id IS NULL)
    OR EXISTS (SELECT 1 FROM tenant_memberships tm WHERE tm.user_id=u.id
        AND tm.tenant_id=scope.tenant_id AND tm.is_active)))
            """
        ),
        {"project": project_id},
    )
    return sorted({(kind, identifier) for kind, identifier in rows})
