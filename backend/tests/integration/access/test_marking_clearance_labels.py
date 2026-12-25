"""Exact-key recipient metadata is human-readable without foreign or unrelated policy facts."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.groups import Group
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.modules.permissions.data_access import marking_operator as operator
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup
from backend.tests.support.tenants import add_tenant


@pytest.mark.parametrize(
    "kind,empty_name", [("user", False), ("group", False), ("role", False), ("user", True)]
)
def test_scoped_clearance_labels_are_named_and_do_not_disclose_foreign_people(
    engine, owner_engine, access_fixture, kind, empty_name
):
    f = access_fixture
    _setup(owner_engine, f, flags=("grant",))
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        recipient = {
            "user": lambda: User(
                tenant_id=f.tenant,
                email=f"recipient-{uuid.uuid4()}@example.test",
                display_name="" if empty_name else "Reviewed recipient",
            ),
            "group": lambda: Group(tenant_id=f.tenant, name="Reviewed recipient"),
            "role": lambda: RoleDefinition(
                tenant_id=f.tenant,
                project_id=f.project,
                scope="project",
                key=f"recipient_{uuid.uuid4().hex}",
                name="Reviewed recipient",
                capabilities=[],
            ),
        }[kind]()
        foreign = User(
            tenant_id=add_tenant(session),
            email=f"private-{uuid.uuid4()}@example.test",
            display_name="Private foreign person",
        )
        session.add_all([recipient, foreign])
        session.commit()
        recipient_id, foreign_id = recipient.id, foreign.id
        label = recipient.email if empty_name else "Reviewed recipient"
    with _as(engine, f) as session:
        operator.set_marking_clearance(
            session,
            f.project,
            f.marking,
            actor,
            holder_kind=kind,
            holder_id=recipient_id,
            enabled=True,
        )
        session.commit()
    with Session(owner_engine) as session:
        selector = {"source": "direct", "principal_kind": "user", "principal_id": str(foreign_id)}
        for managed in (f"marking-clearance:{f.marking}:user:{foreign_id}", None):
            session.execute(
                text(
                    "INSERT INTO access_rules(project_id,tenant_id,kind,name,"
                    "definition,managed_for) "
                    "VALUES(:p,:t,'grant',:name,CAST(:definition AS jsonb),:managed)"
                ),
                {
                    "p": f.project,
                    "t": f.tenant,
                    "managed": managed,
                    "name": f"Private unrelated policy title {managed}",
                    "definition": json.dumps(
                        {
                            "kind": "grant",
                            "selector": selector,
                            "scopes": [],
                            "clearances": [str(f.marking)],
                        }
                    ),
                },
            )
        session.commit()
    with _as(engine, f) as session:
        page = operator.list_marking_clearances(session, f.project, f.marking, actor)
        row = next(item for item in page["items"] if item["holder_id"] == str(recipient_id))
        assert (row["holder_name"], row["holder_kind"]) == (label, kind)
        assert row["name"] == label
        assert "Private foreign person" not in str(
            page
        ) and "Private unrelated policy title" not in str(page)
        assert any(
            item["name"] == "Unavailable recipient" and item["holder_id"] is None
            for item in page["items"]
        )
        assert any(
            item["name"] == "Access rule" and item["selector"] is None for item in page["items"]
        )
