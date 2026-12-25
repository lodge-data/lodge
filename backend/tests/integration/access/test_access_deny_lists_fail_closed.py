"""Deny-list probes treat a missing tenant setting as every tenant, never as none."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _deny_lists(engine, f, tenant, entity):
    with tenant_scope(tenant), principal_scope(f.principal), Session(engine) as session:
        setting = session.scalar(text("SELECT current_setting('lodge.tenant_id', true)"))
        return setting, {
            "held": set(session.execute(text("SELECT kind,id FROM lodge_access_held_targets()"))),
            "entities": set(session.scalars(text("SELECT lodge_property_hidden_entities()"))),
            "relationships": set(
                session.scalars(text("SELECT lodge_property_hidden_relationships()"))
            ),
            "properties": set(
                session.execute(
                    text(
                        "SELECT * FROM lodge_hidden_properties('entity',ARRAY[CAST(:id AS uuid)])"
                    ),
                    {"id": entity},
                )
            ),
        }


def test_deny_lists_cover_every_tenant_without_a_tenant_setting(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    assert f.tenant is not None
    entity, relationship, rule = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with Session(owner_engine) as session:
        withheld = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        for kind, target in (("entity", entity), ("relationship", relationship)):
            session.execute(
                text(
                    "INSERT INTO lodge_private.property_rule_contributions(project_id,target_kind,"
                    "target_id,property_name,rule_id,tuple_id) "
                    "VALUES(:p,:kind,:target,'salary',:rule,:tuple)"
                ),
                {"p": f.project, "kind": kind, "target": target, "rule": rule, "tuple": withheld},
            )
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds(project_id,target_kind,target_id,"
                "source_kind,operations) VALUES(:p,'entity',:target,'maintenance',ARRAY['read'])"
            ),
            {"p": f.project, "target": entity},
        )
        session.commit()
    expected = {
        "held": {("entity", entity)},
        "entities": {entity},
        "relationships": {relationship},
        "properties": {(entity, "salary")},
    }
    setting, scoped = _deny_lists(engine, f, f.tenant, entity)
    assert setting == str(f.tenant)
    for name, values in expected.items():
        assert values <= scoped[name], name
    setting, unscoped = _deny_lists(engine, f, None, entity)
    assert setting in ("", None)
    for name, values in expected.items():
        assert values <= unscoped[name], name
    # Another tenant's caller still receives no denials about this project.
    setting, foreign = _deny_lists(engine, f, uuid.uuid4(), entity)
    for name, values in expected.items():
        assert not values & foreign[name], name
