"""Direct grant intent cannot revive inactive or foreign organization recipients."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.grants import refresh_principal
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.rule_store import RuleError, create_rule
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.tenants import add_tenant


def _rule(f, principal):
    return GrantRule(
        selector=PrincipalSelector(source="direct", principal_kind="user", principal_id=principal),
        scopes=(GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("first",))),),
    )


def test_inactive_recipient_cannot_be_regranted_by_a_stale_direct_rule(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        create_rule(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            name="Direct",
            rule=_rule(f, f.principal.principal_id),
        )
        refresh_principal(
            session,
            f.project,
            "user",
            f.principal.principal_id,
            [],
            KeyResolver(session, f.project),
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_principal_grants WHERE project_id=:p"),
                {"p": f.project},
            )
            == 1
        )
        session.execute(
            text("UPDATE users SET is_active=false WHERE id=:u"), {"u": f.principal.principal_id}
        )
        refresh_principal(
            session,
            f.project,
            "user",
            f.principal.principal_id,
            [],
            KeyResolver(session, f.project),
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_principal_grants WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )


def test_direct_rule_rejects_a_foreign_organization_user(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        foreign = User(
            tenant_id=add_tenant(session),
            email=f"foreign-{uuid.uuid4()}@example.test",
            display_name="Foreign",
        )
        session.add(foreign)
        session.flush()
        with pytest.raises(RuleError):
            create_rule(
                session,
                f.project,
                Actor(uuid.UUID(f.principal.principal_id), administrator=True),
                name="Foreign",
                rule=_rule(f, str(foreign.id)),
            )
