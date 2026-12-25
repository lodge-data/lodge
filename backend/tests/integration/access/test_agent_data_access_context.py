"""An authorized agent tool carries its viewer into the actual database read."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.contracts import Tool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import get_access_principal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.asyncio
async def test_tool_dispatch_stamps_and_restores_its_viewer(
    engine, owner_engine, access_fixture: AccessFixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        for name, key in (("Visible", f.first), ("Hidden", f.second)):
            entity = Entity(
                project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name=name
            )
            session.add(entity)
            session.flush()
            tuple_id = intern_requirements(
                session,
                f.project,
                AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({key}))})),
            )
            session.execute(
                text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
                {"tuple": tuple_id, "id": entity.id},
            )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.first],
        )
        session.commit()

    class ReadTool(Tool):
        def name(self):
            return "query_ontology"

        def schema(self):
            return {"name": self.name(), "parameters": {"type": "object", "properties": {}}}

        def is_read_only(self):
            return True

        async def execute(self, tool_input):
            assert get_access_principal() == f.principal
            assert get_tenant_id() == f.tenant
            with Session(engine) as session:
                return list(
                    session.execute(
                        text("SELECT canonical_name FROM entities WHERE project_id = :p"),
                        {"p": f.project},
                    ).scalars()
                )

    caller = AuthUser(
        user_id=f.principal.principal_id, email="reader@example.test", display_name="Reader"
    )
    tool = AuthorizedTool(
        ReadTool(), session_factory=lambda: Session(engine), project_id=f.project, caller=caller
    )
    with tenant_scope(None), principal_scope(None):
        assert await tool.execute({}) == ["Visible"]
        assert get_access_principal() is None
        assert get_tenant_id() is None
