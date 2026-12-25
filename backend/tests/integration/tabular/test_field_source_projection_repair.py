"""The field-source projection migration repairs values exposed by the old function."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_upgrade_reprojects_existing_independent_fields(owner_engine, access_fixture, monkeypatch):
    f = access_fixture
    migration = importlib.import_module(
        "backend.migrations.versions.0839_restore_field_source_projection"
    )
    with Session(owner_engine) as session:
        monkeypatch.setattr(
            migration, "op", Operations(MigrationContext.configure(session.connection()))
        )
        session.execute(text(migration._function(all_sources=False)))
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Record",
            properties={"secret": "protected", "public": "visible"},
        )
        session.add(entity)
        session.flush()
        required = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({f.marking}))
        )
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:source,"
                "'entity',:id,'secret',:tuple)"
            ),
            {"p": f.project, "source": uuid.uuid4(), "id": entity.id, "tuple": required},
        )
        raw = text("SELECT properties::jsonb ? 'secret' FROM entities WHERE id=:id")
        assert session.scalar(raw, {"id": entity.id})
        migration.upgrade()
        assert not session.scalar(raw, {"id": entity.id})
        migration.downgrade()
        assert "lodge_private.access_field_sources" in session.scalar(
            text(
                "SELECT pg_get_functiondef("
                "'lodge_private.project_property_values(uuid,text,uuid)'::regprocedure)"
            )
        )
        assert session.execute(
            text(
                "SELECT value, access_tuple_id FROM entity_restricted_properties "
                "WHERE entity_id=:id AND property_name='secret'"
            ),
            {"id": entity.id},
        ).one() == ("protected", required)
        session.rollback()
