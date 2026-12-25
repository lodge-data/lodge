"""The indexed hidden-field probe retains clearance and tenant semantics."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_access_field_sources import _field, _grant
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_hidden_field_probe_combines_sources_and_rechecks_clearance(
    engine, owner_engine, access_fixture
):
    fixture = access_fixture
    first = AccessRequirements(
        frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
    )
    second = AccessRequirements(
        frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.second}))})
    )
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="record",
            canonical_name="Protected fields",
            properties={"salary": "private", "secret": "private"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        _field(
            session,
            fixture,
            target,
            uuid.uuid4(),
            intern_requirements(session, fixture.project, second),
            "direct",
        )
        set_rule_properties(
            session, fixture.project, AssetKind.ENTITY, target, uuid.uuid4(), {"salary": first}
        )
        session.commit()

    def hidden(tenant, principal):
        with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
            return set(
                session.execute(
                    text(
                        "SELECT property_name FROM lodge_hidden_properties("
                        "'entity', ARRAY[CAST(:id AS uuid)])"
                    ),
                    {"id": target},
                ).scalars()
            )

    assert hidden(fixture.tenant, fixture.principal) == {"salary", "secret"}
    assert hidden(None, fixture.principal) == {"salary", "secret"}
    assert hidden(uuid.uuid4(), fixture.principal) == set()
    assert hidden(fixture.tenant, None) == set()
    _grant(owner_engine, fixture, fixture.first)
    assert hidden(fixture.tenant, fixture.principal) == {"secret"}
    _grant(owner_engine, fixture, fixture.first, fixture.second)
    assert hidden(fixture.tenant, fixture.principal) == set()
