"""A tenant with every way a person comes to read a project, built as the schema owner.

Rows are written with the owner's connection, where row security does not apply
and the maintenance triggers still run, so what the tests read back is exactly
what a deployment's triggers produced.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope

BUILTIN_VIEWER_KEY = "viewer"


def _id() -> uuid.UUID:
    return uuid.uuid4()


@dataclass
class ProjectReadWorld:
    """Ids of one tenant (plus a second one) and the people who read its projects."""

    tenant: uuid.UUID = field(default_factory=_id)
    other_tenant: uuid.UUID = field(default_factory=_id)
    # People, named by how they come to read project A, B or C.
    owner: uuid.UUID = field(default_factory=_id)
    admin: uuid.UUID = field(default_factory=_id)
    member: uuid.UUID = field(default_factory=_id)
    group_member: uuid.UUID = field(default_factory=_id)
    tenant_role_holder: uuid.UUID = field(default_factory=_id)
    tenant_group_member: uuid.UUID = field(default_factory=_id)
    member_without_read: uuid.UUID = field(default_factory=_id)
    stranger: uuid.UUID = field(default_factory=_id)
    foreign_member: uuid.UUID = field(default_factory=_id)
    # Projects: A has members, B is reached by group, C by a role that cannot read,
    # legacy has no tenant, foreign belongs to the other tenant.
    project_a: uuid.UUID = field(default_factory=_id)
    project_b: uuid.UUID = field(default_factory=_id)
    project_c: uuid.UUID = field(default_factory=_id)
    legacy: uuid.UUID = field(default_factory=_id)
    foreign: uuid.UUID = field(default_factory=_id)
    group: uuid.UUID = field(default_factory=_id)
    tenant_group: uuid.UUID = field(default_factory=_id)
    reading_role: uuid.UUID = field(default_factory=_id)
    tenant_role: uuid.UUID = field(default_factory=_id)
    blind_role: uuid.UUID = field(default_factory=_id)
    viewer_role: uuid.UUID = field(default_factory=_id)

    @property
    def people(self) -> list[uuid.UUID]:
        return [
            self.owner,
            self.admin,
            self.member,
            self.group_member,
            self.tenant_role_holder,
            self.tenant_group_member,
            self.member_without_read,
            self.stranger,
            self.foreign_member,
        ]

    @property
    def projects(self) -> list[uuid.UUID]:
        return [self.project_a, self.project_b, self.project_c, self.legacy, self.foreign]

    def as_project(self, project: uuid.UUID) -> SimpleNamespace:
        tenant = {self.foreign: self.other_tenant, self.legacy: None}.get(project, self.tenant)
        return SimpleNamespace(id=project, tenant_id=tenant)


def _execute(connection: Connection, sql: str, **params: object) -> None:
    connection.execute(text(sql), params)


def add_user(
    connection: Connection, user: uuid.UUID, tenant: uuid.UUID | None, *, admin: bool = False
) -> None:
    _execute(
        connection,
        "INSERT INTO users (id, tenant_id, email, display_name, is_admin, "
        "force_password_change, created_at, updated_at) "
        "VALUES (:id, :tenant, :email, 'Reader', :admin, false, now(), now())",
        id=user,
        tenant=tenant,
        email=f"projread-{user}@test.local",
        admin=admin,
    )


def add_project(
    connection: Connection, project: uuid.UUID, tenant: uuid.UUID | None, owner: uuid.UUID
) -> None:
    _execute(
        connection,
        "INSERT INTO projects (id, name, owner_id, tenant_id, created_at, updated_at) "
        "VALUES (:id, 'Readable', :owner, :tenant, now(), now())",
        id=project,
        owner=owner,
        tenant=tenant,
    )


def add_role(
    connection: Connection,
    role: uuid.UUID,
    tenant: uuid.UUID,
    *,
    scope: str,
    capabilities: list[str],
    reads: bool,
) -> None:
    _execute(
        connection,
        "INSERT INTO role_definitions (id, tenant_id, scope, key, name, capabilities, builtin, "
        "public_label, grants_project_read, created_at, updated_at) "
        "VALUES (:id, :tenant, :scope, :key, :key, CAST(:caps AS jsonb), false, 'member', "
        ":reads, now(), now())",
        id=role,
        tenant=tenant,
        scope=scope,
        key=f"role-{role.hex[:12]}",
        caps=json.dumps(capabilities),
        reads=reads,
    )


def add_member(
    connection: Connection, project: uuid.UUID, user: uuid.UUID, role: uuid.UUID, tenant
) -> None:
    _execute(
        connection,
        "INSERT INTO project_members (id, tenant_id, project_id, user_id, role_id, created_at, "
        "updated_at) VALUES (gen_random_uuid(), :tenant, :project, :user, :role, now(), now())",
        tenant=tenant,
        project=project,
        user=user,
        role=role,
    )


def add_group(
    connection: Connection, group: uuid.UUID, tenant: uuid.UUID, members: list[uuid.UUID]
) -> None:
    _execute(
        connection,
        "INSERT INTO groups (id, tenant_id, name, created_at, updated_at) "
        "VALUES (:id, :tenant, :name, now(), now())",
        id=group,
        tenant=tenant,
        name=f"group-{group}",
    )
    for user in members:
        _execute(
            connection,
            "INSERT INTO group_members (id, tenant_id, group_id, user_id, created_at, updated_at) "
            "VALUES (gen_random_uuid(), :tenant, :group, :user, now(), now())",
            tenant=tenant,
            group=group,
            user=user,
        )


def add_group_project_role(
    connection: Connection, project: uuid.UUID, group: uuid.UUID, role: uuid.UUID, tenant
) -> None:
    _execute(
        connection,
        "INSERT INTO project_group_members (id, tenant_id, project_id, group_id, role_id, "
        "created_at, updated_at) VALUES (gen_random_uuid(), :tenant, :project, :group, :role, "
        "now(), now())",
        tenant=tenant,
        project=project,
        group=group,
        role=role,
    )


def add_tenant_grant(
    connection: Connection,
    tenant: uuid.UUID,
    role: uuid.UUID,
    *,
    user: uuid.UUID | None = None,
    group: uuid.UUID | None = None,
) -> None:
    _execute(
        connection,
        "INSERT INTO tenant_role_grants (id, tenant_id, user_id, group_id, role_id, created_at, "
        "updated_at) VALUES (gen_random_uuid(), :tenant, :user, :group, :role, now(), now())",
        tenant=tenant,
        user=user,
        group=group,
        role=role,
    )


def build_world(connection: Connection) -> ProjectReadWorld:
    w = ProjectReadWorld()
    for tenant in (w.tenant, w.other_tenant):
        _execute(
            connection,
            "INSERT INTO tenants (id, name, slug, display_name, status, settings_json, "
            "created_at, updated_at) VALUES (:id, :name, :slug, :name, 'active', '{}'::jsonb, "
            "now(), now())",
            id=tenant,
            name=f"t-{tenant}",
            slug=f"t-{tenant.hex[:12]}",
        )
    for user in w.people:
        add_user(
            connection,
            user,
            w.other_tenant if user == w.foreign_member else w.tenant,
            admin=user == w.admin,
        )
    viewer = connection.execute(
        text(
            "SELECT id FROM role_definitions WHERE builtin AND key = :key AND scope = 'project' "
            "AND tenant_id IS NULL"
        ),
        {"key": BUILTIN_VIEWER_KEY},
    ).scalar_one()
    w.viewer_role = viewer
    add_role(
        connection,
        w.reading_role,
        w.tenant,
        scope="project",
        capabilities=["project.read"],
        reads=True,
    )
    add_role(
        connection,
        w.tenant_role,
        w.tenant,
        scope="tenant",
        capabilities=["project.read"],
        reads=True,
    )
    add_role(
        connection,
        w.blind_role,
        w.tenant,
        scope="project",
        capabilities=["asset.read.metadata"],
        reads=False,
    )
    for project, tenant in (
        (w.project_a, w.tenant),
        (w.project_b, w.tenant),
        (w.project_c, w.tenant),
        (w.legacy, None),
        (w.foreign, w.other_tenant),
    ):
        add_project(connection, project, tenant, w.owner)
    add_member(connection, w.project_a, w.member, w.viewer_role, w.tenant)
    add_member(connection, w.project_c, w.member_without_read, w.blind_role, w.tenant)
    # A person of another tenant added to this tenant's project reads nothing there.
    add_member(connection, w.project_a, w.foreign_member, w.viewer_role, w.tenant)
    add_group(connection, w.group, w.tenant, [w.group_member])
    add_group_project_role(connection, w.project_b, w.group, w.reading_role, w.tenant)
    add_group(connection, w.tenant_group, w.tenant, [w.tenant_group_member])
    add_tenant_grant(connection, w.tenant, w.tenant_role, user=w.tenant_role_holder)
    add_tenant_grant(connection, w.tenant, w.tenant_role, group=w.tenant_group)
    return w


def drop_world(connection: Connection, w: ProjectReadWorld) -> None:
    for sql in (
        "DELETE FROM entities WHERE project_id = ANY(:projects)",
        "DELETE FROM conversations WHERE project_id = ANY(:projects)",
        "DELETE FROM documents WHERE project_id = ANY(:projects)",
        "DELETE FROM principal_visible_tuples WHERE project_id = ANY(:projects)",
        "DELETE FROM access_principal_grants WHERE project_id = ANY(:projects)",
        "DELETE FROM access_tuples WHERE project_id = ANY(:projects)",
        "DELETE FROM access_keys WHERE project_id = ANY(:projects)",
        "DELETE FROM access_dimensions WHERE project_id = ANY(:projects)",
        "DELETE FROM tenant_role_grants WHERE tenant_id = ANY(:tenants)",
        "DELETE FROM projects WHERE id = ANY(:projects) OR owner_id = ANY(:people) "
        "OR owner_id IN (SELECT id FROM users WHERE email LIKE 'projread-%')",
        "DELETE FROM groups WHERE tenant_id = ANY(:tenants)",
        "DELETE FROM users WHERE id = ANY(:people) OR email LIKE 'projread-%'",
        "DELETE FROM role_definitions WHERE id = ANY(:roles)",
        "DELETE FROM tenants WHERE id = ANY(:tenants)",
    ):
        connection.execute(
            text(sql),
            {
                "projects": w.projects,
                "tenants": [w.tenant, w.other_tenant],
                "people": w.people,
                "roles": [w.reading_role, w.tenant_role, w.blind_role],
            },
        )


@contextmanager
def project_read_world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with owner_engine.begin() as connection:
        world = build_world(connection)
    try:
        yield world
    finally:
        with owner_engine.begin() as connection:
            drop_world(connection, world)


def readable_projects(connection: Connection, user: uuid.UUID) -> set[uuid.UUID]:
    """The projects ``principal_readable_projects`` holds for a person."""
    return set(
        connection.execute(
            text(
                "SELECT project_id FROM principal_readable_projects "
                "WHERE principal_kind = 'user' AND principal_id = :id"
            ),
            {"id": str(user)},
        ).scalars()
    )


def rows_seen(
    engine: Engine,
    principal: AccessPrincipal | None,
    tenant: uuid.UUID | None,
    sql: str,
    **params: object,
) -> set[uuid.UUID]:
    """What a statement returns to the runtime role, with no filter of the caller's own."""
    with Session(engine) as session, tenant_scope(tenant), principal_scope(principal):
        try:
            return {row[0] for row in session.execute(text(sql), params)}
        finally:
            session.rollback()
