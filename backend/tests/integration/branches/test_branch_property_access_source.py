"""A branch working copy inherits restricted fields only from the record it forks."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _restricted(session, entity_id):
    return session.scalar(
        text(
            "SELECT value FROM entity_restricted_properties "
            "WHERE entity_id=:id AND property_name='salary'"
        ),
        {"id": entity_id},
    )


def test_branch_copy_cannot_inherit_another_branchs_restricted_fields(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        main = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Payroll record",
            properties={"salary": "main value", "title": "Analyst"},
        )
        draft, review = (
            ProjectBranch(project_id=f.project, tenant_id=f.tenant, name=name)
            for name in ("Draft", "Review")
        )
        session.add_all([main, draft, review])
        session.flush()
        set_rule_properties(
            session,
            f.project,
            AssetKind.ENTITY,
            main.id,
            uuid.uuid4(),
            {"salary": AccessRequirements(markings=frozenset({f.marking}))},
        )
        with selected_branch_scope(draft.id):
            draft_copy = ensure_working_copy(
                session, main, resource_kind="entity", display_name="Draft copy"
            )
            session.flush()
        assert _restricted(session, draft_copy.id) == "main value"
        session.execute(
            text(
                "UPDATE entity_restricted_properties SET value='\"draft only value\"'::jsonb "
                "WHERE entity_id=:id AND property_name='salary'"
            ),
            {"id": draft_copy.id},
        )
        stray = session.scalar(
            text(
                "INSERT INTO entities(id,created_at,updated_at,project_id,tenant_id,entity_type,"
                "canonical_name,properties,project_branch_id) VALUES (gen_random_uuid(),now(),"
                "now(),:p,:t,'person','Payroll record','{\"title\":\"Analyst\"}'::jsonb,"
                ":branch) RETURNING id"
            ),
            {"p": f.project, "t": f.tenant, "branch": review.id},
        )
        with pytest.raises(DBAPIError, match="not the forked record"), session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO project_branch_changes(id,created_at,updated_at,tenant_id,"
                    "project_id,branch_id,resource_kind,resource_id,logical_resource_id,"
                    "display_name,change_type) VALUES (gen_random_uuid(),now(),now(),:t,:p,"
                    ":branch,'entity',:copy,:source,'Review copy','updated')"
                ),
                {
                    "t": f.tenant,
                    "p": f.project,
                    "branch": review.id,
                    "copy": stray,
                    "source": draft_copy.id,
                },
            )
        assert _restricted(session, stray) is None
        with selected_branch_scope(review.id):
            review_copy = ensure_working_copy(
                session, main, resource_kind="entity", display_name="Review copy"
            )
            session.flush()
        assert _restricted(session, review_copy.id) == "main value"
        session.rollback()


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
def test_branch_copy_inherits_restricted_fields_from_merged_main(owner_engine, access_fixture):
    from backend.models.projects.projects import Project
    from backend.tests.support.main_membership import create_branch, join_main

    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        project = session.get(Project, f.project)
        merged = create_branch(session, project, "Merged")
        review = create_branch(session, project, "Review")
        with selected_branch_scope(merged.id):
            source = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=merged.id,
                entity_type="person",
                canonical_name="Payroll record",
                properties={"salary": "merged value", "title": "Analyst"},
            )
            session.add(source)
            session.flush()
        join_main(session, project, merged)
        set_rule_properties(
            session,
            f.project,
            AssetKind.ENTITY,
            source.id,
            uuid.uuid4(),
            {"salary": AccessRequirements(markings=frozenset({f.marking}))},
        )
        with selected_branch_scope(review.id):
            copied = ensure_working_copy(
                session, source, resource_kind="entity", display_name="Review copy"
            )
            session.flush()
        assert _restricted(session, copied.id) == "merged value"
        assert not session.scalar(
            text("SELECT properties::jsonb ? 'salary' FROM entities WHERE id=:id"),
            {"id": copied.id},
        )
        session.rollback()


@pytest.mark.parametrize("invalid_member", ["compacted", "project", "tenant"])
def test_branch_copy_rejects_invalid_main_membership(owner_engine, access_fixture, invalid_member):
    from backend.models.projects.projects import Project
    from backend.tests.support.main_membership import create_branch, join_main

    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        project = session.get(Project, f.project)
        merged = create_branch(session, project, "Merged")
        review = create_branch(session, project, "Review")
        with selected_branch_scope(merged.id):
            source = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=merged.id,
                entity_type="person",
                canonical_name="Payroll record",
                properties={"salary": "protected"},
            )
            session.add(source)
            session.flush()
        join_main(session, project, merged)
        set_rule_properties(
            session,
            f.project,
            AssetKind.ENTITY,
            source.id,
            uuid.uuid4(),
            {"salary": AccessRequirements(markings=frozenset({f.marking}))},
        )
        # Change only the membership assertion; the source remains in its original
        # access family. A different project must exist to satisfy the FK.
        if invalid_member == "project":
            other = Project(name="Other project", owner_id=project.owner_id, tenant_id=f.tenant)
            session.add(other)
            session.flush()
            session.execute(
                text("UPDATE project_main_members SET project_id=:p WHERE branch_id=:b"),
                {"p": other.id, "b": merged.id},
            )
        elif invalid_member == "tenant":
            session.execute(
                text("UPDATE project_main_members SET tenant_id=:t WHERE branch_id=:b"),
                {"t": uuid.uuid4(), "b": merged.id},
            )
        else:
            session.execute(
                text("UPDATE project_main_members SET state='compacted' WHERE branch_id=:b"),
                {"b": merged.id},
            )
        stray = session.scalar(
            text(
                "INSERT INTO entities(id,created_at,updated_at,project_id,tenant_id,entity_type,"
                "canonical_name,properties,project_branch_id) VALUES (gen_random_uuid(),now(),"
                "now(),:p,:t,'person','Payroll record','{}'::jsonb,:branch) RETURNING id"
            ),
            {"p": f.project, "t": f.tenant, "branch": review.id},
        )
        with pytest.raises(DBAPIError, match="not the forked record"), session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO project_branch_changes(id,created_at,updated_at,tenant_id,"
                    "project_id,branch_id,resource_kind,resource_id,logical_resource_id,"
                    "display_name,change_type) VALUES (gen_random_uuid(),now(),now(),:t,:p,"
                    ":branch,'entity',:copy,:source,'Review copy','updated')"
                ),
                {
                    "t": f.tenant,
                    "p": f.project,
                    "branch": review.id,
                    "copy": stray,
                    "source": source.id,
                },
            )
        assert _restricted(session, stray) is None
        session.rollback()


def test_branch_copy_inherits_restricted_relationship_from_merged_main(
    owner_engine, access_fixture
):
    from backend.models.knowledge.entities import EntityRelationship
    from backend.models.projects.projects import Project
    from backend.tests.support.main_membership import create_branch, join_main

    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        project = session.get(Project, f.project)
        merged = create_branch(session, project, "Merged")
        review = create_branch(session, project, "Review")
        endpoints = [
            Entity(project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name=n)
            for n in ("From", "To")
        ]
        session.add_all(endpoints)
        session.flush()
        with selected_branch_scope(merged.id):
            source = EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=merged.id,
                from_entity_id=endpoints[0].id,
                to_entity_id=endpoints[1].id,
                relationship_type="review",
                properties={"salary": "merged relationship"},
            )
            session.add(source)
            session.flush()
        join_main(session, project, merged)
        set_rule_properties(
            session,
            f.project,
            AssetKind.RELATIONSHIP,
            source.id,
            uuid.uuid4(),
            {"salary": AccessRequirements(markings=frozenset({f.marking}))},
        )
        with selected_branch_scope(review.id):
            copied = ensure_working_copy(
                session, source, resource_kind="relationship", display_name="Review copy"
            )
            session.flush()
        assert (
            session.scalar(
                text(
                    "SELECT value FROM entity_restricted_properties "
                    "WHERE relationship_id=:id AND property_name='salary'"
                ),
                {"id": copied.id},
            )
            == "merged relationship"
        )
        assert not session.scalar(
            text("SELECT properties::jsonb ? 'salary' FROM entity_relationships WHERE id=:id"),
            {"id": copied.id},
        )
        session.rollback()


def test_branch_property_migration_restores_previous_function(owner_engine, monkeypatch):
    import importlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = importlib.import_module(
        "backend.migrations.versions.0838_branch_property_main_members"
    )
    with owner_engine.connect() as connection, connection.begin() as transaction:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        definition = text(
            "SELECT pg_get_functiondef("
            "'lodge_private.inherit_branch_property_access()'::regprocedure)"
        )
        migration.downgrade()
        assert "project_main_members" not in connection.scalar(definition)
        migration.upgrade()
        assert "project_main_members" in connection.scalar(definition)
        transaction.rollback()
