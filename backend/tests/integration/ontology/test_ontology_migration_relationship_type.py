"""Integration tests for ontology rename + backfill."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.ontology.ontology_migration_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# rename_relationship_type — service-layer
# ---------------------------------------------------------------------------


class TestRenameRelationshipType:
    def test_renames_row_and_backfills_relationships(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant = uuid.uuid4()
        project = _seed_project(db_session, owner=admin_user)
        create_type_definition(db_session, tenant_id=tenant, name="person", display_name="P")
        db_session.commit()
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="works_at",
            display_name="Works At",
            from_entity_type="person",
            to_entity_type="person",
            cardinality="many_to_many",
        )
        db_session.commit()
        a = _seed_entity(
            db_session,
            project_id=project.id,
            tenant_id=tenant,
            canonical_name="A",
        )
        b = _seed_entity(
            db_session,
            project_id=project.id,
            tenant_id=tenant,
            canonical_name="B",
        )
        rel = EntityRelationship(
            project_id=project.id,
            tenant_id=tenant,
            from_entity_id=a.id,
            to_entity_id=b.id,
            relationship_type="works_at",
        )
        db_session.add(rel)
        db_session.commit()
        report = rename_relationship_type(
            db_session,
            tenant_id=tenant,
            old_name="works_at",
            new_name="employed_by",
        )
        db_session.commit()
        assert report.relationships_updated == 1
        db_session.refresh(rel)
        assert rel.relationship_type == "employed_by"

    def test_collision_409(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant, name="p", display_name="P")
        db_session.commit()
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="a",
            display_name="A",
            from_entity_type="p",
            to_entity_type="p",
            cardinality="many_to_many",
        )
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="b",
            display_name="B",
            from_entity_type="p",
            to_entity_type="p",
            cardinality="many_to_many",
        )
        db_session.commit()
        with pytest.raises(NameCollisionError):
            rename_relationship_type(
                db_session,
                tenant_id=tenant,
                old_name="a",
                new_name="b",
            )
