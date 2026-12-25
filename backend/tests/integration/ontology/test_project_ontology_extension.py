"""Integration tests for the effective ontology view of a project."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.knowledge.entities import OntologySchema
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    create_relationship_type as _create_relationship_type,
)
from backend.modules.ontology import (
    create_type_definition as _create_type_definition,
)
from backend.modules.ontology import (
    deprecate_type_definition,
    effective_ontology,
)

pytestmark = pytest.mark.integration


def create_type_definition(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    resolved_project_id = project_id or tenant_id
    if resolved_project_id is not None and session.get(Project, resolved_project_id) is None:
        owner = session.exec(select(User)).first()
        assert owner is not None
        session.add(
            Project(
                id=resolved_project_id,
                name=f"Project {resolved_project_id}",
                owner_id=owner.id,
                tenant_id=tenant_id,
            )
        )
        session.flush()
    return _create_type_definition(
        session,
        tenant_id=tenant_id,
        project_id=resolved_project_id,
        **kwargs,
    )


def create_relationship_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    resolved_project_id = project_id or tenant_id
    if resolved_project_id is not None and session.get(Project, resolved_project_id) is None:
        owner = session.exec(select(User)).first()
        assert owner is not None
        session.add(
            Project(
                id=resolved_project_id,
                name=f"Project {resolved_project_id}",
                owner_id=owner.id,
                tenant_id=tenant_id,
            )
        )
        session.flush()
    return _create_relationship_type(
        session,
        tenant_id=tenant_id,
        project_id=resolved_project_id,
        **kwargs,
    )


def _make_project(
    db_session: Session,
    *,
    owner_id: uuid.UUID,
    tenant_id: uuid.UUID | None = None,
    name: str = "Project A",
) -> Project:
    project_id = tenant_id or uuid.uuid4()
    existing = db_session.get(Project, project_id)
    if existing is not None:
        return existing
    p = Project(
        id=project_id,
        name=name,
        description="",
        owner_id=owner_id,
        tenant_id=tenant_id,
    )
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)
    return p


def _schema(db_session: Session, project: Project) -> OntologySchema:
    """The project's legacy local-definition row."""

    schema = OntologySchema(project_id=project.id, tenant_id=project.tenant_id)
    db_session.add(schema)
    db_session.commit()
    return schema


class TestEffectiveOntology:
    def test_effective_view_combines_project_registry_and_local(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant = uuid.uuid4()
        # Library: "person".
        person = create_type_definition(
            db_session, tenant_id=tenant, name="person", display_name="Person"
        )
        db_session.commit()
        # Project: references library "person" + has local "custom_thing".
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant)
        # Add a local type to the project's existing JSONB schema.
        schema = _schema(db_session, project)
        schema.entity_types = [
            {
                "name": "custom_thing",
                "display_name": "Custom Thing",
                "properties": [{"name": "x", "type": "string", "temporal": False}],
            }
        ]
        db_session.add(schema)
        db_session.commit()

        view = effective_ontology(db_session, project=project)
        # Both types appear, sorted by name.
        names = [r.name for r in view.entity_types]
        assert names == ["custom_thing", "person"]
        # Source badges per row.
        person_row = next(r for r in view.entity_types if r.name == "person")
        custom_row = next(r for r in view.entity_types if r.name == "custom_thing")
        assert person_row.source == "project"
        assert person_row.registry_id == person.id
        assert custom_row.source == "local"
        assert custom_row.registry_id is None

    def test_local_overrides_project_registry_on_name_collision(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Library: "person" with role+title properties.
        # Project: local "person" with role property only.
        # Effective view: project's local overrides — only ONE
        # row for "person", marked as "local".
        tenant = uuid.uuid4()
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="Person",
            properties=[
                {"name": "role", "type": "string", "temporal": False},
                {"name": "title", "type": "string", "temporal": False},
            ],
        )
        db_session.commit()
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant)
        schema = _schema(db_session, project)
        schema.entity_types = [
            {
                "name": "person",  # collides with project registry
                "display_name": "Project Person",
                "properties": [{"name": "role", "type": "string", "temporal": False}],
            }
        ]
        db_session.add(schema)
        db_session.commit()

        view = effective_ontology(db_session, project=project)
        person_rows = [r for r in view.entity_types if r.name == "person"]
        # Only one row — local won.
        assert len(person_rows) == 1
        assert person_rows[0].source == "local"
        assert person_rows[0].display_name == "Project Person"

    def test_project_registry_deprecation_surfaces_in_view(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Library type marked deprecated_at; the effective view
        # tags the row with deprecated=True so admin UIs can
        # render a warning.
        tenant = uuid.uuid4()
        retired = create_type_definition(
            db_session, tenant_id=tenant, name="legacy", display_name="L"
        )
        db_session.commit()
        deprecate_type_definition(db_session, retired.id)
        db_session.commit()
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant)
        db_session.commit()
        view = effective_ontology(db_session, project=project)
        legacy = next(r for r in view.entity_types if r.name == "legacy")
        assert legacy.deprecated is True

    def test_no_schema_returns_empty(self, db_session: Session, admin_user: User) -> None:
        # Project has never had any ontology config — empty view.
        tenant = uuid.uuid4()
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant)
        view = effective_ontology(db_session, project=project)
        assert view.entity_types == []
        assert view.relationship_types == []

    def test_entity_type_extras_carry_the_bindings_it_declares(
        self, db_session: Session, admin_user: User
    ) -> None:
        """An app reading the effective view is the one consumer that cannot
        reach the registry, and it needs to know how a type declares itself:
        where it goes on the map and how it renders there, and when it holds.
        A type with no bindings keeps empty extras, so nothing that read
        ``{}`` before changes."""

        tenant = uuid.uuid4()
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant)
        create_type_definition(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="hazard",
            display_name="Hazard",
            properties=[
                {"name": "shape", "type": "geometry"},
                {"name": "occurred_at", "type": "date", "temporal": False},
                {"name": "expires_at", "type": "date", "temporal": False},
            ],
            geo_binding={"kind": "geojson", "geometry_property": "shape", "render_as": "cluster"},
            time_binding={"valid_from_property": "occurred_at", "valid_to_property": "expires_at"},
        )
        create_type_definition(
            db_session, tenant_id=tenant, project_id=project.id, name="plain", display_name="Plain"
        )
        db_session.commit()
        view = effective_ontology(db_session, project=project)
        hazard = next(r for r in view.entity_types if r.name == "hazard")
        assert hazard.extras["geo_binding"]["render_as"] == "cluster"
        assert hazard.extras["geo_binding"]["kind"] == "geojson"
        assert hazard.extras["time_binding"] == {
            "valid_from_property": "occurred_at",
            "valid_to_property": "expires_at",
        }
        plain = next(r for r in view.entity_types if r.name == "plain")
        assert plain.extras == {}

    def test_relationship_extras_from_project_registry(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Library relationship has from/to/cardinality; effective
        # view surfaces them in the row's ``extras`` dict.
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="a", display_name="A")
        create_type_definition(db_session, tenant_id=tenant, name="b", display_name="B")
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="links",
            display_name="Links",
            from_entity_type="a",
            to_entity_type="b",
            cardinality="many_to_many",
        )
        db_session.commit()
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant)
        db_session.commit()
        view = effective_ontology(db_session, project=project)
        links = next(r for r in view.relationship_types if r.name == "links")
        assert links.extras["from_entity_type"] == "a"
        assert links.extras["to_entity_type"] == "b"
        assert links.extras["cardinality"] == "many_to_many"


class TestCrossProjectTenantIdMutation:
    def test_project_tenant_change_preserves_project_refs(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Project-owned references are keyed by project_id. If a
        # project's tenant_id is corrected after references are
        # attached, the ontology remains project-local instead of
        # disappearing through the old tenant-scoped filter.
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant_a, name="person", display_name="P")
        db_session.commit()
        project = _make_project(db_session, owner_id=admin_user.id, tenant_id=tenant_a)
        db_session.commit()
        # Mutate project's tenant_id (operator move).
        project.tenant_id = tenant_b
        db_session.add(project)
        db_session.commit()
        view = effective_ontology(db_session, project=project)
        assert [row.name for row in view.entity_types] == ["person"]
