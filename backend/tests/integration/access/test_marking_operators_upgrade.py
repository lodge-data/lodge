"""Upgrade real pre-operator sealed fields through the shipped Alembic loader."""

import uuid

from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)


@at_access_revision("0702")
def test_actual_operator_upgrade_preserves_legacy_sealed_field(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    key = uuid.uuid4()
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        entity = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="record",
            canonical_name="Migrated record",
            properties={"secret": "Complete saved classification"},
        )
        insert_at_revision(session, entity)
        identifier = entity.id
        session.execute(
            text(
                (
                    "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,nam"
                    "e,sealed) SELECT :key,tenant_id,project_id,dimension_id,:value,'Sealed"
                    " legacy field',true FROM access_keys WHERE id=:old"
                )
            ),
            {"key": key, "value": str(key), "old": f.marking},
        )
        requirement = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({key}))
        )
        session.execute(
            text(
                (
                    "INSERT INTO lodge_private.property_rule_contributions(project_id,targe"
                    "t_kind,target_id,property_name,rule_id,tuple_id) VALUES(:p,'entity',:i"
                    "d,'secret',:source,:tuple)"
                )
            ),
            {"p": f.project, "id": identifier, "source": source, "tuple": requirement},
        )
        session.execute(
            text("SELECT lodge_private.refresh_property_projection(:p,'entity',:id)"),
            {"p": f.project, "id": identifier},
        )
        floor = session.scalar(
            text(
                (
                    "SELECT id FROM lodge_private.sealed_requirements WHERE project_id=:p A"
                    "ND key_id=:key AND property_name='secret' AND removed_at IS NULL"
                )
            ),
            {"p": f.project, "key": key},
        )
        assert floor is not None
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.property_rule_contributions "
                    "WHERE rule_id=:floor"
                ),
                {"floor": floor},
            )
            == 1
        )
        session.commit()
    command.upgrade(migration_config(owner_engine), "0703")
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.property_rule_contributions "
                    "WHERE rule_id=:floor"
                ),
                {"floor": floor},
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    (
                        "SELECT count(*) FROM access_requirement_contributions WHERE project_id"
                        "=:p AND source_kind='direct' AND source_id=:floor AND property_name='s"
                        "ecret'"
                    )
                ),
                {"p": f.project, "floor": floor},
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT value FROM entity_restricted_properties WHERE entity_id=:id"),
                {"id": identifier},
            )
            == "Complete saved classification"
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.scalar(text("SELECT properties FROM entities WHERE id=:id"), {"id": identifier})
            == {}
        )
        assert not session.execute(
            text("SELECT value FROM entity_restricted_properties WHERE entity_id=:id"),
            {"id": identifier},
        ).all()
