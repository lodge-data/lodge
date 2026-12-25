"""Independent field effects govern values, mirrors, history and source evidence."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.contributions import replace_source_contributions
from backend.modules.permissions.data_access.property_values import (
    readable_values,
    set_rule_properties,
    withdraw_rule_properties,
)
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def field_schema(owner_engine):
    source = Path(__file__).parents[3] / "migrations/sql/0703_access_field_sources.sql"
    with owner_engine.begin() as connection:
        if not connection.scalar(text("SELECT to_regclass('lodge_private.access_field_sources')")):
            connection.execute(text(source.read_text()))
    print("TABLES0703_SETUPCOMPLETE", flush=True)


def _field(session, f, entity, source, required, kind="lineage"):
    session.execute(
        text(
            "SELECT lodge_private.set_access_field_contribution(:p,:kind,:source,"
            "'entity',:id,'secret',:tuple)"
        ),
        {"p": f.project, "kind": kind, "source": source, "id": entity, "tuple": required},
    )


def _grant(owner_engine, f, *keys):
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.UUID(f.principal.principal_id),
            key_ids=keys,
        )
        session.commit()


def test_independent_field_sources_survive_rule_and_root_withdrawal(
    field_schema, owner_engine, engine, access_fixture
):
    f = access_fixture
    direct, lineage, rule = (uuid.uuid4() for _ in range(3))
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Field sources",
            properties={"secret": "protected value", "public": "visible value"},
        )
        session.add(entity)
        session.flush()
        identifier = entity.id
        first = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        second = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.second}))})),
        )
        _field(session, f, identifier, direct, first, "direct")
        _field(session, f, identifier, lineage, second)
        set_rule_properties(
            session,
            f.project,
            AssetKind.ENTITY,
            identifier,
            rule,
            {
                "secret": AccessRequirements(
                    frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
                )
            },
        )
        session.commit()
        assert withdraw_rule_properties(session, f.project, rule) == 1
        assert (
            replace_source_contributions(
                session, f.project, source_kind="lineage", source_id=lineage, contributions=[]
            )
            == 0
        )
        session.commit()
        assert (
            session.scalar(
                text("SELECT count(*) FROM lodge_private.access_field_sources WHERE project_id=:p"),
                {"p": f.project},
            )
            == 2
        )
    _grant(owner_engine, f, f.first)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        entity = session.get(Entity, identifier)
        assert entity is not None
        assert (
            session.scalar(
                text("SELECT access_tuple_id FROM entities WHERE id=:id"), {"id": identifier}
            )
            is None
        )
        assert entity.properties == {"public": "visible value"}
        assert readable_values(session, AssetKind.ENTITY, [identifier]) == {}
        assert identifier in session.scalars(text("SELECT lodge_property_hidden_entities()"))
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(
                text(
                    "SELECT lodge_private.set_access_field_contribution(:p,'direct',:s,"
                    "'entity',:id,'secret',NULL)"
                ),
                {"p": f.project, "s": direct, "id": identifier},
            )
    _grant(owner_engine, f, f.first, f.second)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            readable_values(session, AssetKind.ENTITY, [identifier])[identifier]["secret"]
            == "protected value"
        )
    with Session(owner_engine) as session:
        _field(session, f, identifier, lineage, None)
        session.commit()
    _grant(owner_engine, f, f.first)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            readable_values(session, AssetKind.ENTITY, [identifier])[identifier]["secret"]
            == "protected value"
        )


def test_configured_absent_field_cannot_be_written_in_the_public_payload(
    field_schema, owner_engine, engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Future field",
            properties={"public": "visible"},
        )
        session.add(entity)
        session.flush()
        identifier = entity.id
        required = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        _field(session, f, identifier, uuid.uuid4(), required, "direct")
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        for assignments in (
            "properties=CAST(:value AS jsonb)",
            "context_summary='secret summary'",
        ):
            with pytest.raises(DBAPIError), session.begin_nested():
                session.execute(
                    text(f"UPDATE entities SET {assignments} WHERE id=:id"),
                    {
                        "id": identifier,
                        "value": '{"secret":"first protected value","public":"visible"}',
                    },
                )
    _grant(owner_engine, f, f.first)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        session.execute(
            text(
                "UPDATE entities SET properties=CAST(:value AS jsonb),"
                "context_summary='secret summary' WHERE id=:id"
            ),
            {"id": identifier, "value": '{"secret":"first protected value","public":"visible"}'},
        )
        session.commit()
        root = session.get(Entity, identifier)
        assert root.properties == {"public": "visible"}
        assert root.context_summary == ""
        assert (
            readable_values(session, AssetKind.ENTITY, [identifier])[identifier]["secret"]
            == "first protected value"
        )
    _grant(owner_engine, f)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert readable_values(session, AssetKind.ENTITY, [identifier]) == {}


def test_restored_root_reprojects_independent_fields_and_history_keeps_withdrawn_floor(
    field_schema, owner_engine, engine, access_fixture
):
    from backend.modules.versions.core.service import create_version

    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Restored fields",
            properties={"secret": "old private value"},
        )
        session.add(entity)
        session.flush()
        identifier = entity.id
        required = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        _field(session, f, identifier, source, required)
        create_version(
            session,
            "entity",
            identifier,
            {"properties": {"secret": "old private value"}},
            tenant_id=f.tenant,
        )
        session.commit()
        version_id = session.scalar(
            text("SELECT id FROM asset_versions WHERE asset_id=:id"), {"id": identifier}
        )
        session.delete(session.get(Entity, identifier))
        session.commit()
        session.add(
            Entity(
                id=identifier,
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Restored fields",
                properties={"secret": "restored private value"},
            )
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(Entity, identifier).properties == {}
        assert readable_values(session, AssetKind.ENTITY, [identifier]) == {}
    with Session(owner_engine) as session:
        _field(session, f, identifier, source, None)
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(Entity, identifier).properties["secret"] == "restored private value"
        assert (
            session.scalar(text("SELECT id FROM asset_versions WHERE id=:id"), {"id": version_id})
            is None
        )


def test_legacy_sealed_field_moves_to_independent_direct_source_without_removal(
    field_schema, owner_engine, engine, access_fixture
):
    f = access_fixture
    floor, key = uuid.uuid4(), uuid.uuid4()
    with Session(owner_engine) as session:
        dimension = session.scalar(
            text("SELECT dimension_id FROM access_keys WHERE id=:id"), {"id": f.marking}
        )
        session.execute(
            text(
                "INSERT INTO access_keys(id,project_id,tenant_id,dimension_id,value,name,sealed) "
                "VALUES(:id,:p,:t,:d,'sealed-field','Sealed field',true)"
            ),
            {"id": key, "p": f.project, "t": f.tenant, "d": dimension},
        )
        required = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({key}))
        )
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Legacy sealed field",
            properties={"secret": "legacy protected value"},
        )
        session.add(entity)
        session.flush()
        identifier = entity.id
        session.execute(
            text(
                "INSERT INTO lodge_private.sealed_requirements(id,project_id,target_kind,target_id,"
                "operation,property_name,key_id,tuple_id) "
                "VALUES(:floor,:p,'entity',:id,'read','secret',:key,:tuple)"
            ),
            {"floor": floor, "p": f.project, "id": identifier, "key": key, "tuple": required},
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions("
                "project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES(:p,'entity',:id,'secret',:floor,:tuple)"
            ),
            {"p": f.project, "id": identifier, "floor": floor, "tuple": required},
        )
        session.execute(
            text("SELECT lodge_private.refresh_property_projection(:p,'entity',:id)"),
            {"p": f.project, "id": identifier},
        )
        session.commit()
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_requirement_contributions WHERE source_id=:id"),
                {"id": floor},
            )
            == 0
        )
        source = Path(__file__).parents[3] / "migrations/sql/0703_access_field_backfill.sql"
        session.execute(text(source.read_text()))
        session.commit()
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.property_rule_contributions "
                    "WHERE rule_id=:id"
                ),
                {"id": floor},
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT source_kind FROM access_requirement_contributions WHERE source_id=:id"
                ),
                {"id": floor},
            )
            == "direct"
        )
        with pytest.raises(DBAPIError), session.begin_nested():
            _field(session, f, identifier, floor, None, "direct")
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(Entity, identifier).properties == {}
        assert readable_values(session, AssetKind.ENTITY, [identifier]) == {}


def test_direct_column_source_is_scoped_to_its_project_and_hidden_by_shared_metadata_reader(
    field_schema, owner_engine, engine, access_fixture
):
    from backend.core.tables.access.metadata import table_metadata
    from backend.models.tables.data_tables import DataTable
    from backend.modules.versions.core.service import create_version

    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Field-scoped table",
            pg_table_name=f"field_{uuid.uuid4().hex}",
            columns=[{"name": "public", "type": "TEXT"}, {"name": "SecretValue", "type": "TEXT"}],
            row_count=0,
            storage_format="native",
        )
        session.add(table)
        session.flush()
        identifier = table.id
        create_version(
            session, "datatable", identifier, {"columns": table.columns}, tenant_id=f.tenant
        )
        version_id = session.scalar(
            text("SELECT id FROM asset_versions WHERE asset_id=:id"), {"id": identifier}
        )
        required = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        statement = text(
            "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:source,"
            "'datatable',:id,'SecretValue',:tuple)"
        )
        params = {"p": f.project, "source": source, "id": identifier, "tuple": required}
        session.execute(statement, params)
        session.commit()
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(statement, {**params, "p": uuid.uuid4()})
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        metadata = table_metadata(session, session.get(DataTable, identifier))
        assert [column["name"] for column in metadata.columns] == ["public"]
        assert (
            session.scalar(text("SELECT id FROM asset_versions WHERE id=:id"), {"id": version_id})
            is None
        )
    _grant(owner_engine, f, f.first)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        metadata = table_metadata(session, session.get(DataTable, identifier))
        assert [column["name"] for column in metadata.columns] == ["public", "SecretValue"]

    with Session(owner_engine) as session:
        session.execute(statement, {**params, "tuple": None})
        session.commit()
    _grant(owner_engine, f)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        metadata = table_metadata(session, session.get(DataTable, identifier))
        assert len(metadata.columns) == 2
        assert (
            session.scalar(text("SELECT id FROM asset_versions WHERE id=:id"), {"id": version_id})
            is None
        )


def test_relationship_field_projection_and_write_do_not_access_entity_only_summary(
    field_schema, owner_engine, engine, access_fixture
):
    from backend.models.knowledge.entities import EntityRelationship

    f = access_fixture
    with Session(owner_engine) as session:
        endpoints = [
            Entity(
                project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name=name
            )
            for name in ("From", "To")
        ]
        session.add_all(endpoints)
        session.flush()
        relation = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=endpoints[0].id,
            to_entity_id=endpoints[1].id,
            relationship_type="review",
            properties={"secret": "first", "public": "visible"},
        )
        session.add(relation)
        session.flush()
        identifier = relation.id
        required = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:id,"
                "'relationship',:id,'secret',:tuple)"
            ),
            {"p": f.project, "id": identifier, "tuple": required},
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(EntityRelationship, identifier).properties == {"public": "visible"}
        assert readable_values(session, AssetKind.RELATIONSHIP, [identifier]) == {}
    _grant(owner_engine, f, f.first)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        session.execute(
            text(
                "UPDATE entity_relationships SET properties="
                '\'{"secret":"updated","public":"visible"}\'::jsonb WHERE id=:id'
            ),
            {"id": identifier},
        )
        session.commit()
        assert session.get(EntityRelationship, identifier).properties == {"public": "visible"}
        assert (
            readable_values(session, AssetKind.RELATIONSHIP, [identifier])[identifier]["secret"]
            == "updated"
        )
