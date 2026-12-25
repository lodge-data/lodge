"""Library definer functions admit only signed, exact, transaction-bound inputs."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.service_accounts import ServiceAccount
from backend.modules.library import operations as library
from backend.modules.library.authorization import authorize_call
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

_CALLS = (
    "root(:project)",
    "create_folder(:project,:root,'Injected')",
    "rename_folder(:project,:root,'Injected')",
    "ensure_paths(:project,:root,ARRAY['Injected']::text[])",
    "create_shortcut(:project,:root,'folder',:root,'Injected')",
    "rename_shortcut(:project,:root,'Injected')",
    "move(:project,'[]'::jsonb,:root,false)",
    "set_folder_access(:project,:root,'[]'::jsonb,'{}'::uuid[],false)",
    "access_names(:project,'{}'::uuid[])",
    "access_vocabulary(:project)",
    "item_access(:project,'folder',:root,NULL,NULL)",
    "trash(:project,'[]'::jsonb)",
    "restore(:project,'{}'::uuid[])",
    "delete_forever(:project,'{}'::uuid[])",
)


def _refused(session: Session, sql: str, parameters: dict) -> None:
    with pytest.raises(DBAPIError) as error, session.begin_nested():
        session.execute(text(sql), parameters)
    assert error.value.orig.pgcode == "42501"


@pytest.mark.parametrize("call", _CALLS)
def test_runtime_context_alone_cannot_call_any_library_definer(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture, call: str
) -> None:
    f = access_fixture
    with Session(owner_engine) as owner:
        root = library.project_root(owner, f.project)
        owner.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        _refused(session, "SELECT lodge_library_" + call, {"project": f.project, "root": root})


def test_signed_inputs_cannot_authorize_different_names_operations_or_actors(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": f.principal.principal_id},
        )
        root = library.project_root(owner, f.project)
        owner.commit()
    actor = AuthUser(
        user_id=f.principal.principal_id, email="reader@example.test", display_name="Reader"
    )
    parameters = {"project": f.project, "parent": root, "name": "Allowed"}
    create = "SELECT lodge_library_create_folder(:project,:parent,:name)"
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_call(session, actor, "create_folder", parameters)
        _refused(session, create, {**parameters, "name": "Substituted"})
        _refused(session, "SELECT lodge_library_rename_folder(:project,:parent,:name)", parameters)
        with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))):
            _refused(session, create, parameters)
        folder = session.execute(text(create), parameters).scalar_one()
        session.commit()
        # A receipt never survives into a later transaction on the same connection.
        _refused(session, create, parameters)
    with Session(owner_engine) as owner:
        assert (
            owner.scalar(text("SELECT name FROM asset_folders WHERE id=:id"), {"id": folder})
            == "Allowed"
        )


def test_active_service_accounts_use_only_the_library_audience_and_lose_it_on_deactivation(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as owner:
        account = ServiceAccount(
            name="Organizer", tenant_id=f.tenant, created_by=uuid.UUID(f.principal.principal_id)
        )
        owner.add(account)
        owner.flush()
        account_id = account.id
        root = library.project_root(owner, f.project)
        owner.commit()
    principal = AccessPrincipal("service_account", str(account_id))
    actor = AuthUser(
        user_id=str(account_id),
        email="machine@invalid.local",
        display_name="Organizer",
        principal_kind="service_account",
        tenant_id=f.tenant,
    )
    with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
        folder = library.create_folder(session, f.project, root, "Automated", actor=actor)
        assert folder
        session.commit()
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            session.execute(text("SELECT lodge_authorize_library_call('{}',repeat('0',64))"))
        assert error.value.orig.pgcode == "42501"
    with Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE service_accounts SET deactivated_at=now() WHERE id=:id"),
            {"id": account_id},
        )
        owner.commit()
    with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
        with pytest.raises(DBAPIError) as error:
            authorize_call(
                session,
                actor,
                "create_folder",
                {"project": f.project, "parent": root, "name": "Denied"},
            )
        assert error.value.orig.pgcode == "42501"
