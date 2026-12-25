"""Service-layer integration tests for ontology-aware autocomplete."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    KIND_ENTITY_TYPE,
    KIND_PROPERTY,
    KIND_RELATIONSHIP_TYPE,
    MissingEntityTypeError,
    TypeNotFoundError,
    UnknownKindError,
    deprecate_type_definition,
)
from backend.tests.integration.ontology.ontology_autocomplete_test_helpers import (
    create_relationship_type,
    create_type_definition,
    suggest,
)

pytestmark = pytest.mark.integration


class TestSuggestEntityType:
    def test_empty_q_lists_all(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        for n in ("zebra", "apple", "mango"):
            create_type_definition(db_session, tenant_id=tenant, name=n, display_name=n.title())
        db_session.commit()
        results = suggest(db_session, tenant_id=tenant, kind=KIND_ENTITY_TYPE, q="")
        assert [r.name for r in results] == ["apple", "mango", "zebra"]

    def test_prefix_match_case_insensitive(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        for n in ("person", "place", "organization"):
            create_type_definition(db_session, tenant_id=tenant, name=n, display_name=n.title())
        db_session.commit()
        # Uppercase needle still matches lowercase library.
        results = suggest(db_session, tenant_id=tenant, kind=KIND_ENTITY_TYPE, q="P")
        assert {r.name for r in results} == {"person", "place"}

    def test_no_substring_match(self, db_session: Session, project: Project) -> None:
        # Prefix-only - "ace" must NOT match "place".
        tenant = project.id
        create_type_definition(db_session, tenant_id=tenant, name="place", display_name="P")
        db_session.commit()
        results = suggest(db_session, tenant_id=tenant, kind=KIND_ENTITY_TYPE, q="ace")
        assert results == []

    def test_deprecated_sinks_to_bottom(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        active = create_type_definition(
            db_session, tenant_id=tenant, name="alive", display_name="A"
        )
        dep = create_type_definition(
            db_session, tenant_id=tenant, name="abandoned", display_name="A"
        )
        db_session.commit()
        deprecate_type_definition(db_session, dep.id)
        db_session.commit()
        results = suggest(db_session, tenant_id=tenant, kind=KIND_ENTITY_TYPE, q="a")
        # Active "alive" comes first even though "abandoned" is
        # alphabetically earlier.
        assert [r.name for r in results] == ["alive", "abandoned"]
        # Deprecation flag exposed.
        assert results[0].deprecated is False
        assert results[1].deprecated is True
        # Avoid unused-suppression for `active`; serves as
        # documentation that we wired both rows.
        _ = active

    def test_extra_carries_property_count(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[
                {"name": "email", "type": "string", "temporal": False},
                {"name": "year_of_birth", "type": "number", "temporal": False},
            ],
        )
        db_session.commit()
        results = suggest(db_session, tenant_id=tenant, kind=KIND_ENTITY_TYPE, q="p")
        assert results[0].extra["property_count"] == 2

    def test_limit_clamped(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        for i in range(5):
            create_type_definition(
                db_session, tenant_id=tenant, name=f"t_{i}", display_name=f"T{i}"
            )
        db_session.commit()
        results = suggest(db_session, tenant_id=tenant, kind=KIND_ENTITY_TYPE, q="", limit=3)
        assert len(results) == 3

    def test_project_scoped(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        a = project.id
        other_project = Project(id=uuid.uuid4(), name="Other Project", owner_id=admin_user.id)
        db_session.add(other_project)
        db_session.flush()
        b = other_project.id
        create_type_definition(db_session, tenant_id=a, name="a_secret", display_name="A")
        create_type_definition(db_session, tenant_id=b, name="b_secret", display_name="B")
        db_session.commit()
        a_results = suggest(db_session, tenant_id=a, kind=KIND_ENTITY_TYPE, q="")
        # Project A's results contain only A's row.
        assert {r.name for r in a_results} == {"a_secret"}


class TestSuggestRelationshipType:
    def test_lists_with_endpoints(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        create_type_definition(db_session, tenant_id=tenant, name="organization", display_name="O")
        db_session.commit()
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="works_at",
            display_name="Works At",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality="many_to_one",
        )
        db_session.commit()
        results = suggest(
            db_session,
            tenant_id=tenant,
            kind=KIND_RELATIONSHIP_TYPE,
            q="w",
        )
        assert [r.name for r in results] == ["works_at"]
        assert results[0].extra == {
            "from_entity_type": "person",
            "to_entity_type": "organization",
            "cardinality": "many_to_one",
        }

    def test_deprecated_relationship_sinks_to_bottom(
        self, db_session: Session, project: Project
    ) -> None:
        # Coverage gap caught by /simplify: relationship-type
        # ranking has the same active-then-deprecated tier as
        # entity types, but only the entity-type path was
        # tested. Pin both sides so a sort-key regression on
        # the relationship path doesn't slip through.
        from backend.modules.ontology import deprecate_relationship_type

        tenant = project.id
        create_type_definition(db_session, tenant_id=tenant, name="p", display_name="P")
        db_session.commit()
        # Alphabetically: "abandons" < "knows".
        # Deprecating "abandons" must sink it below "knows"
        # despite the alphabetical ordering.
        dep = create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="abandons",
            display_name="A",
            from_entity_type="p",
            to_entity_type="p",
            cardinality="many_to_many",
        )
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="knows",
            display_name="K",
            from_entity_type="p",
            to_entity_type="p",
            cardinality="many_to_many",
        )
        db_session.commit()
        deprecate_relationship_type(db_session, dep.id)
        db_session.commit()
        results = suggest(
            db_session,
            tenant_id=tenant,
            kind=KIND_RELATIONSHIP_TYPE,
            q="",
        )
        # Active "knows" first; deprecated "abandons" after.
        assert [r.name for r in results] == ["knows", "abandons"]
        assert results[0].deprecated is False
        assert results[1].deprecated is True


class TestSuggestProperty:
    def test_lists_declared_properties(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[
                {"name": "email", "type": "string", "required": True, "temporal": False},
                {"name": "year_of_birth", "type": "number", "temporal": False},
            ],
        )
        db_session.commit()
        results = suggest(
            db_session,
            tenant_id=tenant,
            kind=KIND_PROPERTY,
            entity_type="person",
            q="",
        )
        assert [r.name for r in results] == ["email", "year_of_birth"]
        # Required marker is preserved on the wire.
        email = next(r for r in results if r.name == "email")
        assert email.extra["type"] == "string"
        assert email.extra.get("required") is True

    def test_filters_by_prefix(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[
                {"name": "email", "type": "string", "temporal": False},
                {"name": "year_of_birth", "type": "number", "temporal": False},
            ],
        )
        db_session.commit()
        results = suggest(
            db_session,
            tenant_id=tenant,
            kind=KIND_PROPERTY,
            entity_type="person",
            q="e",
        )
        assert [r.name for r in results] == ["email"]

    def test_enum_values_preserved(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[
                {
                    "name": "status",
                    "type": "enum",
                    "temporal": False,
                    "enum_values": ["active", "archived"],
                }
            ],
        )
        db_session.commit()
        results = suggest(
            db_session,
            tenant_id=tenant,
            kind=KIND_PROPERTY,
            entity_type="person",
            q="",
        )
        assert results[0].extra["enum_values"] == ["active", "archived"]

    def test_missing_entity_type_raises(self, db_session: Session, project: Project) -> None:
        with pytest.raises(MissingEntityTypeError):
            suggest(
                db_session,
                tenant_id=uuid.uuid4(),
                kind=KIND_PROPERTY,
                q="",
            )

    def test_unknown_entity_type_raises(self, db_session: Session, project: Project) -> None:
        with pytest.raises(TypeNotFoundError):
            suggest(
                db_session,
                tenant_id=uuid.uuid4(),
                kind=KIND_PROPERTY,
                entity_type="ghost",
                q="",
            )

    def test_deprecated_type_marks_properties(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            name="legacy",
            display_name="L",
            properties=[{"name": "stamp", "type": "string", "temporal": False}],
        )
        db_session.commit()
        deprecate_type_definition(db_session, row.id)
        db_session.commit()
        results = suggest(
            db_session,
            tenant_id=tenant,
            kind=KIND_PROPERTY,
            entity_type="legacy",
            q="",
        )
        assert results[0].deprecated is True


class TestKindDispatch:
    def test_unknown_kind_raises(self, db_session: Session, project: Project) -> None:
        with pytest.raises(UnknownKindError):
            suggest(
                db_session,
                tenant_id=uuid.uuid4(),
                kind="something",
                q="",
            )
