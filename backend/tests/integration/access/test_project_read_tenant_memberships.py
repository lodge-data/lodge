"""Active secondary organization memberships grant project read under RLS.

A user whose primary ``users.tenant_id`` belongs to organization A can hold an
active ``tenant_memberships`` row in organization B. ``principal_readable_projects``
must admit the projects they are granted in B without letting their primary
``users.is_admin`` flag widen to ungranted projects in B, and must follow
membership activation, deactivation, and removal.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    add_member,
    add_tenant_grant,
    add_user,
    project_read_world,
    readable_projects,
    rows_seen,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


def _try_insert_conversation(
    engine: Engine,
    user: uuid.UUID,
    tenant: uuid.UUID,
    project: uuid.UUID,
) -> bool:
    """Attempt a runtime-role conversation insert and roll back."""
    principal = AccessPrincipal("user", str(user))
    with Session(engine) as session, tenant_scope(tenant), principal_scope(principal):
        try:
            session.execute(
                text(
                    "INSERT INTO conversations "
                    "(id, tenant_id, project_id, user_id, starred, visible_in_chat_list, "
                    "created_at, updated_at, origin_api_key_ids) "
                    "VALUES (:id, :tenant, :project, :user, false, true, now(), now(), '[]'::jsonb)"
                ),
                {"id": uuid.uuid4(), "tenant": tenant, "project": project, "user": user},
            )
            return True
        except DBAPIError:
            return False
        finally:
            session.rollback()


def test_secondary_org_member_reads_and_creates_conversations_without_admin_escalation(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    home_admin = uuid.uuid4()
    entity_a = uuid.uuid4()
    entity_b = uuid.uuid4()

    with owner_engine.begin() as conn:
        add_user(conn, home_admin, w.other_tenant, admin=True)
        # Grant project_a in w.tenant BEFORE adding the secondary tenant membership.
        add_member(conn, w.project_a, home_admin, w.viewer_role, w.tenant)
        for eid, project in ((entity_a, w.project_a), (entity_b, w.project_b)):
            conn.execute(
                text(
                    "INSERT INTO entities (id, project_id, tenant_id, entity_type, "
                    "canonical_name, created_at, updated_at) "
                    "VALUES (:id, :project, :tenant, 'person', :name, now(), now())"
                ),
                {"id": eid, "project": project, "tenant": w.tenant, "name": f"E {eid}"},
            )
        # Without an active tenant_memberships row in w.tenant, project_a is not readable.
        assert w.project_a not in readable_projects(conn, home_admin)
        assert w.foreign in readable_projects(conn, home_admin)

    assert not _try_insert_conversation(engine, home_admin, w.tenant, w.project_a)

    # Activating membership in w.tenant populates project_a via trigger, while home
    # users.is_admin must NOT grant access to ungranted projects (project_b / project_c).
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tenant_memberships (user_id, tenant_id, is_active) "
                "VALUES (:u, :t, true)"
            ),
            {"u": home_admin, "t": w.tenant},
        )
        stored = readable_projects(conn, home_admin) & set(w.projects)
        assert w.project_a in stored
        assert w.foreign in stored
        assert w.project_b not in stored
        assert w.project_c not in stored

    assert _try_insert_conversation(engine, home_admin, w.tenant, w.project_a)
    assert not _try_insert_conversation(engine, home_admin, w.tenant, w.project_b)

    seen = rows_seen(
        engine,
        AccessPrincipal("user", str(home_admin)),
        w.tenant,
        "SELECT id FROM entities",
    )
    assert entity_a in seen
    assert entity_b not in seen

    # Full reconciliation preserves the exact same set.
    with owner_engine.begin() as conn:
        conn.execute(text("SELECT lodge_private.sync_readable_projects(NULL, NULL)"))
        reconciled = readable_projects(conn, home_admin) & set(w.projects)
        assert reconciled == stored


def test_tenant_membership_lifecycle_updates_readable_projects(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    person = uuid.uuid4()

    with owner_engine.begin() as conn:
        add_user(conn, person, w.other_tenant, admin=False)
        add_member(conn, w.project_a, person, w.viewer_role, w.tenant)
        conn.execute(
            text(
                "INSERT INTO tenant_memberships (user_id, tenant_id, is_active) "
                "VALUES (:u, :t, true)"
            ),
            {"u": person, "t": w.tenant},
        )
        assert w.project_a in readable_projects(conn, person)

    assert _try_insert_conversation(engine, person, w.tenant, w.project_a)

    # Deactivating membership immediately revokes project read in w.tenant.
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE tenant_memberships SET is_active = false "
                "WHERE user_id = :u AND tenant_id = :t"
            ),
            {"u": person, "t": w.tenant},
        )
        assert w.project_a not in readable_projects(conn, person)

    assert not _try_insert_conversation(engine, person, w.tenant, w.project_a)

    # Reactivating restores it without touching project_members.
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE tenant_memberships SET is_active = true "
                "WHERE user_id = :u AND tenant_id = :t"
            ),
            {"u": person, "t": w.tenant},
        )
        assert w.project_a in readable_projects(conn, person)

    assert _try_insert_conversation(engine, person, w.tenant, w.project_a)

    # Granting a tenant-wide reading role in w.tenant opens every project in w.tenant,
    # and deleting the membership revokes all of them.
    with owner_engine.begin() as conn:
        add_tenant_grant(conn, w.tenant, w.tenant_role, user=person)
        stored = readable_projects(conn, person) & set(w.projects)
        assert {w.project_a, w.project_b, w.project_c} <= stored

        conn.execute(
            text("DELETE FROM tenant_memberships WHERE user_id = :u AND tenant_id = :t"),
            {"u": person, "t": w.tenant},
        )
        assert not (readable_projects(conn, person) & {w.project_a, w.project_b, w.project_c})
