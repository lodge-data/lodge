"""An upgrade stops when a database still holds access policies it cannot convert."""

from __future__ import annotations

import json

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.migrations.access_conversion import LegacyPoliciesPresent
from backend.tests.support import legacy_subject_scopes as legacy
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config

pytestmark = pytest.mark.integration

_BLOCK = {"__lodge_policy__": {"object": "admin"}}


def _revision(owner_engine) -> str:
    with owner_engine.connect() as connection:
        return connection.scalar(text("SELECT version_num FROM alembic_version"))


@at_access_revision("0704b")
def test_an_active_subject_policy_stops_the_upgrade(owner_engine, access_fixture):
    f = access_fixture
    with owner_engine.begin() as connection:
        owner = legacy.user(connection, f.tenant, "owner")
        namespace = (
            legacy.insert(
                connection,
                "identity_namespaces",
                tenant_id=f.tenant,
                name="badge",
                display_name="Badge",
                value_kind="string",
                active=True,
            ),
            "badge",
        )
        role = legacy.role(connection, f.tenant, f.project, "reader", ["project.read"])
        policy = legacy.policy(
            connection, f.project, f.tenant, role, "person", namespace, ["read"], owner
        )

    with pytest.raises(LegacyPoliciesPresent, match=str(f.project)):
        command.upgrade(migration_config(owner_engine), "0705")
    assert _revision(owner_engine) == "0704b"

    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE subject_scope_policies SET active=false WHERE id=:id"), {"id": policy}
        )
    command.upgrade(migration_config(owner_engine), "0705")
    assert _revision(owner_engine) == "0705"


@at_access_revision("0705")
def test_a_stored_policy_block_stops_the_upgrade_and_none_can_be_stored_after(
    owner_engine, access_fixture
):
    f = access_fixture
    with owner_engine.begin() as connection:
        entity = legacy.entity(connection, f.project, f.tenant, "person", "Restricted", _BLOCK)

    with pytest.raises(LegacyPoliciesPresent, match=str(f.project)):
        command.upgrade(migration_config(owner_engine), "0706")
    assert _revision(owner_engine) == "0705"

    with owner_engine.begin() as connection:
        connection.execute(text("UPDATE entities SET properties='{}' WHERE id=:id"), {"id": entity})
    command.upgrade(migration_config(owner_engine), "0706")
    with pytest.raises(IntegrityError, match="no_legacy_policy"), owner_engine.begin() as again:
        again.execute(
            text("UPDATE entities SET properties=CAST(:props AS json) WHERE id=:id"),
            {"props": json.dumps(_BLOCK), "id": entity},
        )
