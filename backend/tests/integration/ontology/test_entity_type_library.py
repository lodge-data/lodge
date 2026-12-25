"""Integration tests for the project-level entity type library."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TYPE_ENUM,
    PROPERTY_TYPE_NUMBER,
    PROPERTY_TYPE_STRING,
)
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    DuplicateNameError,
    InvalidPropertyError,
    create_type_definition,
    deprecate_type_definition,
    get_type_definition_by_name,
    list_type_definitions,
    undeprecate_type_definition,
    update_type_definition,
    validate_properties,
)

pytestmark = pytest.mark.integration


class TestPropertyValidation:
    def test_valid_property_list_passes(self) -> None:
        validate_properties(
            [
                {
                    "name": "title",
                    "type": PROPERTY_TYPE_STRING,
                    "required": True,
                    "temporal": False,
                },
                {"name": "year", "type": PROPERTY_TYPE_NUMBER, "temporal": False},
                {
                    "name": "status",
                    "type": PROPERTY_TYPE_ENUM,
                    "enum_values": ["active", "archived"],
                },
            ]
        )  # does not raise

    def test_empty_list_passes(self) -> None:
        validate_properties([])

    def test_non_list_rejected(self) -> None:
        with pytest.raises(InvalidPropertyError):
            validate_properties({"name": "title", "type": "string", "temporal": False})  # type: ignore[arg-type]

    def test_property_not_dict_rejected(self) -> None:
        with pytest.raises(InvalidPropertyError):
            validate_properties(["not_a_dict"])  # type: ignore[list-item]

    def test_invalid_name_rejected(self) -> None:
        # CamelCase / spaces / leading digit rejected — names
        # must be snake-ish stable identifiers.
        for bad in ("Title", "First Name", "1year", "name-with-hyphen", ""):
            with pytest.raises(InvalidPropertyError):
                validate_properties(
                    [{"name": bad, "type": PROPERTY_TYPE_STRING, "temporal": False}]
                )

    def test_duplicate_property_name_rejected(self) -> None:
        with pytest.raises(InvalidPropertyError, match="duplicates"):
            validate_properties(
                [
                    {"name": "title", "type": PROPERTY_TYPE_STRING, "temporal": False},
                    {"name": "title", "type": PROPERTY_TYPE_NUMBER, "temporal": False},
                ]
            )

    def test_unknown_type_rejected(self) -> None:
        with pytest.raises(InvalidPropertyError):
            validate_properties(
                [{"name": "x", "type": "binary", "temporal": False}]
            )  # 'binary' not in PROPERTY_TYPES

    def test_required_must_be_bool(self) -> None:
        with pytest.raises(InvalidPropertyError):
            validate_properties(
                [{"name": "x", "type": PROPERTY_TYPE_STRING, "required": "yes", "temporal": False}]
            )

    def test_enum_requires_non_empty_values(self) -> None:
        with pytest.raises(InvalidPropertyError, match="enum_values"):
            validate_properties([{"name": "status", "type": PROPERTY_TYPE_ENUM, "temporal": False}])
        with pytest.raises(InvalidPropertyError, match="enum_values"):
            validate_properties(
                [
                    {
                        "name": "status",
                        "type": PROPERTY_TYPE_ENUM,
                        "enum_values": [],
                        "temporal": False,
                    }
                ]
            )

    def test_enum_values_must_be_strings(self) -> None:
        with pytest.raises(InvalidPropertyError):
            validate_properties(
                [
                    {
                        "name": "status",
                        "type": PROPERTY_TYPE_ENUM,
                        "enum_values": ["a", 123],
                    }
                ]
            )

    def test_description_max_length(self) -> None:
        with pytest.raises(InvalidPropertyError):
            validate_properties(
                [
                    {
                        "name": "x",
                        "type": PROPERTY_TYPE_STRING,
                        "description": "x" * 600,
                    }
                ]
            )


class TestCreate:
    def test_create_minimal(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        assert row.id is not None
        assert row.name == "person"
        assert row.display_name == "Person"
        assert row.properties == []
        assert row.deprecated_at is None

    def test_create_with_properties(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="publication",
            display_name="Publication",
            properties=[
                {
                    "name": "title",
                    "type": PROPERTY_TYPE_STRING,
                    "required": True,
                    "temporal": False,
                },
                {"name": "year", "type": PROPERTY_TYPE_NUMBER, "temporal": False},
            ],
        )
        assert len(row.properties) == 2
        assert row.properties[0]["name"] == "title"

    def test_invalid_name_rejected_at_service(self, db_session: Session, project: Project) -> None:
        with pytest.raises(InvalidPropertyError):
            create_type_definition(
                db_session,
                tenant_id=uuid.uuid4(),
                project_id=project.id,
                name="Person",  # uppercase rejected
                display_name="Person",
            )

    def test_invalid_property_rejected_at_service(
        self, db_session: Session, project: Project
    ) -> None:
        with pytest.raises(InvalidPropertyError):
            create_type_definition(
                db_session,
                tenant_id=uuid.uuid4(),
                project_id=project.id,
                name="x",
                display_name="X",
                properties=[{"name": "p", "type": "bogus", "temporal": False}],
            )

    def test_duplicate_name_per_tenant_rejected(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = uuid.uuid4()
        create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        with pytest.raises(DuplicateNameError):
            create_type_definition(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="person",
                display_name="Person Two",
            )

    def test_same_name_different_tenants_allowed(
        self, db_session: Session, project: Project
    ) -> None:
        # Each tenant has its own ontology namespace.
        a = uuid.uuid4()
        b = uuid.uuid4()
        create_type_definition(
            db_session, tenant_id=a, project_id=project.id, name="person", display_name="Person"
        )
        create_type_definition(
            db_session, tenant_id=b, project_id=project.id, name="person", display_name="Person"
        )
        db_session.commit()
        # Both rows exist.
        a_row = get_type_definition_by_name(
            db_session, tenant_id=a, project_id=project.id, name="person"
        )
        b_row = get_type_definition_by_name(
            db_session, tenant_id=b, project_id=project.id, name="person"
        )
        assert a_row is not None and b_row is not None
        assert a_row.id != b_row.id


class TestNullTenantBucket:
    def test_null_tenant_has_own_namespace(self, db_session: Session, project: Project) -> None:
        # NULL-tenant slot doesn't collide with a real tenant
        # using the same name.
        real_tenant = uuid.uuid4()
        create_type_definition(
            db_session, tenant_id=None, project_id=project.id, name="person", display_name="Person"
        )
        create_type_definition(
            db_session,
            tenant_id=real_tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        null_row = get_type_definition_by_name(
            db_session, tenant_id=None, project_id=project.id, name="person"
        )
        real_row = get_type_definition_by_name(
            db_session, tenant_id=real_tenant, project_id=project.id, name="person"
        )
        assert null_row is not None
        assert real_row is not None
        assert null_row.id != real_row.id

    def test_null_tenant_duplicate_rejected(self, db_session: Session, project: Project) -> None:
        create_type_definition(
            db_session, tenant_id=None, project_id=project.id, name="person", display_name="Person"
        )
        db_session.commit()
        with pytest.raises(DuplicateNameError):
            create_type_definition(
                db_session,
                tenant_id=None,
                project_id=project.id,
                name="person",
                display_name="Person Two",
            )


class TestList:
    def test_list_excludes_deprecated_by_default(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = uuid.uuid4()
        active = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="active",
            display_name="Active",
        )
        deprecated = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="dep",
            display_name="Deprecated",
        )
        db_session.commit()
        deprecate_type_definition(db_session, deprecated.id)
        db_session.commit()
        rows = list_type_definitions(db_session, tenant_id=tenant, project_id=project.id)
        ids = {r.id for r in rows}
        assert active.id in ids
        assert deprecated.id not in ids

    def test_list_includes_deprecated_when_opted_in(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = uuid.uuid4()
        deprecated = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="dep",
            display_name="Deprecated",
        )
        db_session.commit()
        deprecate_type_definition(db_session, deprecated.id)
        db_session.commit()
        rows = list_type_definitions(
            db_session, tenant_id=tenant, project_id=project.id, include_deprecated=True
        )
        ids = {r.id for r in rows}
        assert deprecated.id in ids

    def test_list_orders_by_name(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        create_type_definition(
            db_session, tenant_id=tenant, project_id=project.id, name="zebra", display_name="Z"
        )
        create_type_definition(
            db_session, tenant_id=tenant, project_id=project.id, name="apple", display_name="A"
        )
        db_session.commit()
        rows = list_type_definitions(db_session, tenant_id=tenant, project_id=project.id)
        assert [r.name for r in rows] == ["apple", "zebra"]

    def test_list_scopes_to_tenant(self, db_session: Session, project: Project) -> None:
        a = uuid.uuid4()
        b = uuid.uuid4()
        create_type_definition(
            db_session, tenant_id=a, project_id=project.id, name="a_type", display_name="A"
        )
        create_type_definition(
            db_session, tenant_id=b, project_id=project.id, name="b_type", display_name="B"
        )
        db_session.commit()
        a_rows = list_type_definitions(db_session, tenant_id=a, project_id=project.id)
        # Tenant A only sees its own type.
        assert {r.name for r in a_rows} == {"a_type"}


class TestUpdate:
    def test_partial_update(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        updated = update_type_definition(
            db_session,
            type_id=row.id,
            display_name="Researcher",
        )
        assert updated is not None
        assert updated.display_name == "Researcher"
        # Name unchanged (scope-immutable; no kwarg accepted).
        assert updated.name == "person"

    def test_update_replaces_properties(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
            properties=[{"name": "title", "type": PROPERTY_TYPE_STRING, "temporal": False}],
        )
        db_session.commit()
        updated = update_type_definition(
            db_session,
            type_id=row.id,
            properties=[
                {"name": "title", "type": PROPERTY_TYPE_STRING, "temporal": False},
                {"name": "year", "type": PROPERTY_TYPE_NUMBER, "temporal": False},
            ],
        )
        assert updated is not None
        assert len(updated.properties) == 2

    def test_update_validates_new_properties(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        with pytest.raises(InvalidPropertyError):
            update_type_definition(
                db_session,
                type_id=row.id,
                properties=[{"name": "x", "type": "bogus", "temporal": False}],
            )

    def test_update_unknown_returns_none(self, db_session: Session, project: Project) -> None:
        result = update_type_definition(
            db_session,
            type_id=uuid.uuid4(),
            display_name="X",
        )
        assert result is None


class TestDeprecation:
    def test_deprecate_sets_timestamp(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        deprecated = deprecate_type_definition(db_session, row.id)
        assert deprecated is not None
        assert deprecated.deprecated_at is not None

    def test_deprecate_idempotent(self, db_session: Session, project: Project) -> None:
        # Second call refreshes the timestamp; both succeed.
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        first = deprecate_type_definition(db_session, row.id)
        assert first is not None and first.deprecated_at is not None
        first_at = first.deprecated_at
        db_session.commit()
        second = deprecate_type_definition(db_session, row.id)
        assert second is not None and second.deprecated_at is not None
        # The timestamp moved forward (or stayed equal in micro-fast tests).
        assert second.deprecated_at >= first_at

    def test_undeprecate_clears_timestamp(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        deprecate_type_definition(db_session, row.id)
        db_session.commit()
        undeprecated = undeprecate_type_definition(db_session, row.id)
        assert undeprecated is not None
        assert undeprecated.deprecated_at is None
