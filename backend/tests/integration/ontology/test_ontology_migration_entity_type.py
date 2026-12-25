"""Integration tests for ontology rename + backfill."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.ontology.ontology_migration_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# rename_entity_type — service-layer
# ---------------------------------------------------------------------------


class TestRenameEntityType:
    def test_validates_new_name(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        db_session.commit()
        with pytest.raises(InvalidNameError):
            rename_entity_type(
                db_session,
                tenant_id=tenant,
                old_name="person",
                new_name="Researcher",  # uppercase rejected
            )

    def test_missing_source_404(self, db_session: Session) -> None:
        with pytest.raises(TypeNotFoundError):
            rename_entity_type(
                db_session,
                tenant_id=uuid.uuid4(),
                old_name="ghost",
                new_name="phantom",
            )

    def test_collision_409(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        create_type_definition(db_session, tenant_id=tenant, name="researcher", display_name="R")
        db_session.commit()
        with pytest.raises(NameCollisionError):
            rename_entity_type(
                db_session,
                tenant_id=tenant,
                old_name="person",
                new_name="researcher",
            )

    def test_idempotent_same_name(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        db_session.commit()
        report = rename_entity_type(
            db_session,
            tenant_id=tenant,
            old_name="person",
            new_name="person",
        )
        assert report.entities_updated == 0
        assert report.relationship_endpoints_updated == 0

    def test_renames_type_row(self, db_session: Session, admin_user: User) -> None:
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        db_session.commit()
        rename_entity_type(
            db_session,
            tenant_id=tenant,
            old_name="person",
            new_name="researcher",
        )
        db_session.commit()
        # Old name is gone, new one is there.
        from backend.modules.ontology import get_type_definition_by_name

        project = _ensure_project(db_session, tenant_id=tenant)
        old = get_type_definition_by_name(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
        )
        new = get_type_definition_by_name(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="researcher",
        )
        assert old is None
        assert new is not None

    def test_backfills_entities(self, db_session: Session, admin_user: User) -> None:
        tenant = uuid.uuid4()
        project = _ensure_project(db_session, tenant_id=None, owner=admin_user)
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        # Three entities under the old type name + one decoy
        # under a different type that must NOT be migrated.
        for name in ("Alice", "Bob", "Carol"):
            _seed_entity(
                db_session,
                project_id=project.id,
                tenant_id=tenant,
                entity_type="person",
                canonical_name=name,
            )
        decoy = _seed_entity(
            db_session,
            project_id=project.id,
            tenant_id=tenant,
            entity_type="organization",
            canonical_name="Acme",
        )
        db_session.commit()
        report = rename_entity_type(
            db_session,
            tenant_id=tenant,
            old_name="person",
            new_name="researcher",
        )
        db_session.commit()
        assert report.entities_updated == 3
        live = list(db_session.scalars(select(Entity).where(Entity.project_id == project.id)))
        types = {e.canonical_name: e.entity_type for e in live}
        assert types == {
            "Alice": "researcher",
            "Bob": "researcher",
            "Carol": "researcher",
            "Acme": "organization",
        }
        # Decoy untouched.
        db_session.refresh(decoy)
        assert decoy.entity_type == "organization"

    def test_backfills_relationship_endpoints(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        create_type_definition(db_session, tenant_id=tenant, name="organization", display_name="O")
        db_session.commit()
        # Three relationship types: person→org, org→person, *→org.
        # The wildcard one must NOT be touched (its endpoint is "*",
        # not "person").
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="works_at",
            display_name="Works At",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality="many_to_one",
        )
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="employs",
            display_name="Employs",
            from_entity_type="organization",
            to_entity_type="person",
            cardinality="one_to_many",
        )
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="references",
            display_name="References",
            from_entity_type="*",
            to_entity_type="organization",
            cardinality="many_to_many",
        )
        db_session.commit()
        report = rename_entity_type(
            db_session,
            tenant_id=tenant,
            old_name="person",
            new_name="researcher",
        )
        db_session.commit()
        # Two endpoints should match: works_at.from + employs.to.
        # "references" stays (wildcard from, organization to).
        assert report.relationship_endpoints_updated == 2
        from backend.models.knowledge.relationship_type_definitions import (
            RelationshipTypeDefinition,
        )

        rels = list(
            db_session.scalars(
                select(RelationshipTypeDefinition).where(
                    RelationshipTypeDefinition.tenant_id == tenant
                )
            )
        )
        by_name = {r.name: r for r in rels}
        assert by_name["works_at"].from_entity_type == "researcher"
        assert by_name["works_at"].to_entity_type == "organization"
        assert by_name["employs"].from_entity_type == "organization"
        assert by_name["employs"].to_entity_type == "researcher"
        assert by_name["references"].from_entity_type == "*"
        assert by_name["references"].to_entity_type == "organization"

    def test_self_loop_relationship_endpoints_double_count(self, db_session: Session) -> None:
        # A self-loop relationship type (person → person) has
        # BOTH endpoints set to the renamed type. Both UPDATEs
        # should fire and both row mutations should land.
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        db_session.commit()
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="knows",
            display_name="Knows",
            from_entity_type="person",
            to_entity_type="person",
            cardinality="many_to_many",
        )
        db_session.commit()
        report = rename_entity_type(
            db_session,
            tenant_id=tenant,
            old_name="person",
            new_name="researcher",
        )
        db_session.commit()
        # 1 row matches both endpoints; counter is 2.
        assert report.relationship_endpoints_updated == 2
        from backend.models.knowledge.relationship_type_definitions import (
            RelationshipTypeDefinition,
        )

        knows = db_session.scalar(
            select(RelationshipTypeDefinition).where(RelationshipTypeDefinition.name == "knows")
        )
        assert knows is not None
        assert knows.from_entity_type == "researcher"
        assert knows.to_entity_type == "researcher"

    def test_validates_old_name(self, db_session: Session) -> None:
        # /security guardrail: library callers (CLI, scripts)
        # don't get Pydantic shape validation, so the service
        # must reject malformed old_name explicitly. Pydantic
        # max_length=64 on the request model catches HTTP
        # callers; this test pins the library-direct path.
        tenant = uuid.uuid4()
        with pytest.raises(InvalidNameError):
            rename_entity_type(
                db_session,
                tenant_id=tenant,
                old_name="Bad Name With Space",
                new_name="researcher",
            )

    def test_backfills_project_schemas_to_type(self, db_session: Session, admin_user: User) -> None:
        # Coverage gap caught by /simplify: the previous test only
        # exercised `from_type` rewrite; the symmetric `to_type`
        # branch needs its own assertion to lock in.
        create_type_definition(db_session, tenant_id=None, name="organization", display_name="O")
        db_session.commit()
        project = _ensure_project(db_session, tenant_id=None, owner=admin_user)
        schema = OntologySchema(
            project_id=project.id,
            entity_types=[],
            relationship_types=[
                {
                    "name": "works_at",
                    "from_type": "person",
                    "to_type": "organization",
                }
            ],
        )
        db_session.add(schema)
        db_session.commit()
        rename_entity_type(
            db_session,
            tenant_id=None,
            old_name="organization",
            new_name="institution",
        )
        db_session.commit()
        db_session.refresh(schema)
        assert schema.relationship_types[0]["to_type"] == "institution"
        # `from_type` was 'person' (not the rename target) — must
        # be untouched.
        assert schema.relationship_types[0]["from_type"] == "person"

    def test_backfills_project_schemas(self, db_session: Session, admin_user: User) -> None:
        # OntologySchema has project-local entity_types JSONB
        # (project-extension compatibility) — those entries also need
        # renaming when an entity type's name rotates.
        tenant = uuid.uuid4()
        # Project lives under tenant_id=NULL (pre-tenant) —
        # but the rename is scoped to a real tenant. The local
        # JSONB rewrite should NOT touch projects in other
        # tenants. Pre-tenant every project has tenant_id=NULL,
        # so we test rename within that bucket.
        # Re-setup with NULL-tenant rename to avoid the
        # cross-tenant project-tenant coupling.
        create_type_definition(db_session, tenant_id=None, name="person", display_name="P")
        db_session.commit()
        project = _ensure_project(db_session, tenant_id=None, owner=admin_user)
        schema = OntologySchema(
            project_id=project.id,
            entity_types=[{"name": "person", "properties": ["role"]}],
            relationship_types=[
                {"name": "works_at", "from_type": "person", "to_type": "organization"}
            ],
        )
        db_session.add(schema)
        db_session.commit()
        # Rename under NULL tenant (matches the project).
        report = rename_entity_type(
            db_session,
            tenant_id=None,
            old_name="person",
            new_name="researcher",
        )
        db_session.commit()
        assert report.project_schemas_updated == 1
        db_session.refresh(schema)
        assert schema.entity_types[0]["name"] == "researcher"
        # Relationship endpoint via from_type/to_type rewritten too.
        assert schema.relationship_types[0]["from_type"] == "researcher"
        # Avoid the unused-suppression: tenant placeholder used
        # for documentation only.
        _ = tenant
