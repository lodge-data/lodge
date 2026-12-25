"""Saved audiences become independent, revocable canonical access decisions."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.migrations.legacy_audience_models import AssetAudienceGrant, AssetAudiencePolicy
from backend.models.access.groups import Group, GroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.workspaces.app import AppWorkspace
from backend.modules.permissions.data_access.rule_store import list_rules
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_access_rules_engine import _run
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
@pytest.mark.parametrize("principal_kind", ["user", "group", "role"])
@at_access_revision("0699")
def test_audience_upgrade_preserves_independent_floors_and_current_membership(
    engine, owner_engine, access_fixture, principal_kind
):
    f = access_fixture
    config = migration_config(owner_engine)
    with Session(owner_engine) as session:
        owner = User(
            tenant_id=f.tenant, email=f"owner-{uuid.uuid4()}@example.test", display_name="Owner"
        )
        insert_at_revision(session, owner)
        owner_id = owner.id
        session.execute(
            text("UPDATE projects SET owner_id=:u WHERE id=:p"), {"u": owner_id, "p": f.project}
        )
        source = AppWorkspace(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Saved audience",
            source_files={"index.tsx": "complete-source" * 10_000},
        )
        insert_at_revision(session, source)
        source_id = source.id
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text("UPDATE app_workspaces SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": requirement, "id": source_id},
        )
        principal_id = uuid.UUID(f.principal.principal_id)
        if principal_kind == "group":
            group = Group(tenant_id=f.tenant, name=f"Audience {uuid.uuid4()}")
            insert_at_revision(session, group)
            principal_id = group.id
            member = GroupMember(
                tenant_id=f.tenant, group_id=group.id, user_id=uuid.UUID(f.principal.principal_id)
            )
            insert_at_revision(session, member)
            membership = member.id
        elif principal_kind == "role":
            role = RoleDefinition(
                tenant_id=f.tenant,
                project_id=f.project,
                key=f"audience_{uuid.uuid4().hex}",
                name="Audience reader",
                capabilities=["project.read"],
            )
            insert_at_revision(session, role)
            principal_id = role.id
            member = ProjectMember(
                tenant_id=f.tenant,
                project_id=f.project,
                user_id=uuid.UUID(f.principal.principal_id),
                role_id=role.id,
            )
            insert_at_revision(session, member)
            membership = member.id
        policy = AssetAudiencePolicy(
            project_id=f.project, tenant_id=f.tenant, asset_kind="app_workspace", asset_id=source_id
        )
        insert_at_revision(session, policy)
        policy_id = policy.id
        grant = AssetAudienceGrant(
            policy_id=policy_id,
            tenant_id=f.tenant,
            principal_kind=principal_kind,
            principal_id=principal_id,
        )
        insert_at_revision(session, grant)
        grant_id = grant.id
        original = session.scalar(
            text("SELECT to_jsonb(g) FROM asset_audience_grants g WHERE id=:id"), {"id": grant_id}
        )
        session.commit()
    command.upgrade(config, "0700")

    # An audience member opens the app through its publication, which names the
    # project; they hold no membership in it.
    audience_reader = AccessPrincipal(
        f.principal.kind, f.principal.principal_id, viewer_project_id=f.project
    )

    def visible():
        with tenant_scope(f.tenant), principal_scope(audience_reader), Session(engine) as session:
            return set(
                session.scalars(
                    text("SELECT id FROM app_workspaces WHERE project_id=:p"), {"p": f.project}
                )
            )

    assert source_id not in visible(), "An audience must not remove another independent floor"
    with Session(owner_engine) as session:
        stored = session.execute(
            text(
                "SELECT source_snapshot,rule_id FROM "
                "lodge_private.access_retirement_sources WHERE project_id=:p AND source_id=:id"
            ),
            {"p": f.project, "id": grant_id},
        ).one()
        assert stored.source_snapshot == original
    with pytest.raises(RuntimeError, match="audit evidence must be retained"):
        command.downgrade(config, "0699")
    # Today's access code needs today's schema. 0709 retires the saved audience
    # tables, so reaching head also proves removing the old configuration
    # cannot remove the captured decision.
    command.upgrade(config, "head")
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first],
        )
        assert any(rule.id == stored.rule_id for rule in list_rules(session, f.project))
        target = AppWorkspace(project_id=f.project, tenant_id=f.tenant, name="Independent copy")
        session.add(target)
        session.flush()
        target_id = target.id
        session.execute(
            text("SELECT lodge_private.copy_read_floor(:p,'app_workspace',:s,:t)"),
            {"p": f.project, "s": source_id, "t": target_id},
        )
        session.execute(
            text("SELECT lodge_private.enqueue_principal_work(:t,:p,'user',:u)"),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id},
        )
        session.commit()
    assert {source_id, target_id} <= visible()
    _run(owner_engine)
    assert {source_id, target_id} <= visible(), "Ordinary refresh preserves migrated intent"
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError):
            session.execute(text("SELECT * FROM lodge_private.access_retirement_sources"))
    with Session(owner_engine) as session:
        if principal_kind == "user":
            session.execute(
                text("UPDATE access_rules SET enabled=false WHERE id=:id"),
                {"id": stored.rule_id},
            )
        else:
            table = "group_members" if principal_kind == "group" else "project_members"
            session.execute(text(f"DELETE FROM {table} WHERE id=:id"), {"id": membership})
        session.execute(
            text("SELECT lodge_private.enqueue_principal_work(:t,:p,'user',:u)"),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id},
        )
        session.commit()
    assert not ({source_id, target_id} & visible()), "Withdrawal closes source and copy immediately"
    _run(owner_engine)
    assert not ({source_id, target_id} & visible())


@at_access_revision("0699")
def test_inconsistent_audience_aborts_the_complete_upgrade(owner_engine, access_fixture):
    f = access_fixture
    config = migration_config(owner_engine)
    invalid = uuid.uuid4()
    with Session(owner_engine) as session:
        session.add(
            AssetAudiencePolicy(
                id=invalid,
                project_id=f.project,
                tenant_id=f.tenant,
                asset_kind="unrecognized_kind",
                asset_id=uuid.uuid4(),
            )
        )
        session.commit()
    with pytest.raises(DBAPIError, match="Unsupported saved audience asset"):
        command.upgrade(config, "head")
    with Session(owner_engine) as session:
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == "0699"
        assert (
            session.scalar(text("SELECT to_regclass('lodge_private.access_retirement_sources')"))
            is None
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_rules WHERE project_id=:p"), {"p": f.project}
            )
            == 0
        )
