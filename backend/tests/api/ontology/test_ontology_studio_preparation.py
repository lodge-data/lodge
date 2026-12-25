"""Native database boundaries and repeatable Studio schema preparation."""

import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text


def operations_before_later_studio_indexes(session):
    """Migration operations on the schema the preparation reviewed.

    Migration 0912 added this index later. The surrounding test transaction rolls it back.
    """

    session.execute(text("DROP INDEX IF EXISTS ix_ontology_studio_views_user_id_fk"))
    return Operations(MigrationContext.configure(session.connection()))


def test_preparation_repeats_without_erasing_preferences(admin_client, db_session, project):
    from sqlalchemy import CheckConstraint, inspect, text

    from backend.migrations.ontology_studio_prepare import prepare_ontology_studio
    from backend.tests.support.owner_privileges import schema_owner

    response = admin_client.patch(
        f"/api/ontology-workspaces/{project.id}",
        json={"settings_json": {"filter": "retained preference"}},
    )
    assert response.status_code == 200, response.text
    with schema_owner(db_session):
        operations = operations_before_later_studio_indexes(db_session)
        prepare_ontology_studio(operations)
        prepare_ontology_studio(operations)
        definition = db_session.execute(
            text("SELECT pg_get_viewdef('public.lodge_visible_asset_references'::regclass,true)")
        ).scalar_one()
        assert definition.count("'ontology_studio'::text") == 1
        from backend.models.workspaces.ontology_studio_views import OntologyStudioView

        schema = inspect(db_session.connection())
        table = OntologyStudioView.__table__
        assert {index["name"] for index in schema.get_indexes(table.name)} == {
            index.name for index in table.indexes
        }
        assert {check["name"] for check in schema.get_check_constraints(table.name)} == {
            constraint.name
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
        }
    assert admin_client.get(f"/api/ontology-workspaces/{project.id}").json()["settings_json"] == {
        "filter": "retained preference"
    }


def test_preparation_refuses_a_different_retained_schema(db_session):
    import pytest
    from sqlalchemy import text

    from backend.migrations.ontology_studio_prepare import prepare_ontology_studio
    from backend.tests.support.owner_privileges import schema_owner

    with schema_owner(db_session), db_session.begin_nested():
        db_session.execute(text("ALTER TABLE ontology_studio_views ADD COLUMN unexpected text"))
        operations = operations_before_later_studio_indexes(db_session)
        with pytest.raises(RuntimeError, match="columns differ"):
            prepare_ontology_studio(operations)


def test_private_view_native_sql_rejects_foreign_branches(
    db_session, project, admin_user, provisioned_tenant
):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.projects import Project
    from backend.tests.support.owner_privileges import schema_owner

    with schema_owner(db_session):
        foreign_project = Project(
            name="Foreign branch project", tenant_id=project.tenant_id, owner_id=admin_user.id
        )
        foreign_tenant_project = Project(
            name="Foreign tenant project", tenant_id=provisioned_tenant.id, owner_id=admin_user.id
        )
        db_session.add_all([foreign_project, foreign_tenant_project])
        db_session.flush()
        branches = [
            ProjectBranch(
                project_id=p.id,
                tenant_id=p.tenant_id,
                name="Native boundary",
                created_by=admin_user.id,
            )
            for p in (project, foreign_project, foreign_tenant_project)
        ]
        db_session.add_all(branches)
        db_session.flush()
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        principal_scope(AccessPrincipal("user", str(admin_user.id), system_admin=True)),
        tenant_scope(project.tenant_id),
    ):
        # Direct SQL runs under the real non-owner role, without ORM or API admission helpers.
        db_session.execute(
            text(
                "SELECT set_config('lodge.principal_kind','user',true),"
                "set_config('lodge.principal_id',:user,true),"
                "set_config('lodge.tenant_id',:tenant,true)"
            ),
            {"user": str(admin_user.id), "tenant": str(project.tenant_id)},
        )
        assert db_session.execute(text("SELECT current_user")).scalar_one() == "lodge_app"
        assert not db_session.execute(
            text("SELECT rolsuper FROM pg_roles WHERE rolname=current_user")
        ).scalar_one()
        values = {
            "id": uuid.uuid4(),
            "project": project.id,
            "tenant": project.tenant_id,
            "user": admin_user.id,
            "branch": None,
        }
        statement = text(
            "INSERT INTO ontology_studio_views(id,project_id,tenant_id,user_id,branch_id) "
            "VALUES(:id,:project,:tenant,:user,:branch)"
        )
        db_session.execute(statement, values)
        assert (
            db_session.execute(
                text("SELECT count(*) FROM ontology_studio_views WHERE id=:id"), values
            ).scalar_one()
            == 1
        )
        values["branch"] = branches[0].id
        values["id"] = uuid.uuid4()
        db_session.execute(statement, values)
        for branch in branches[1:]:
            with pytest.raises(DBAPIError), db_session.begin_nested():
                db_session.execute(statement, {**values, "id": uuid.uuid4(), "branch": branch.id})
            with pytest.raises(DBAPIError), db_session.begin_nested():
                db_session.execute(
                    text("UPDATE ontology_studio_views SET branch_id=:branch WHERE id=:id"),
                    {**values, "branch": branch.id},
                )
        assert (
            db_session.execute(
                text("SELECT branch_id FROM ontology_studio_views WHERE id=:id"), values
            ).scalar_one()
            == branches[0].id
        )


def test_preparation_refuses_retained_reference_tampering(db_session):
    import pytest
    from sqlalchemy import text

    from backend.migrations.ontology_studio_prepare import prepare_ontology_studio
    from backend.tests.support.owner_privileges import schema_owner

    with schema_owner(db_session):
        operations = operations_before_later_studio_indexes(db_session)
        definition = (
            db_session.execute(
                text("SELECT pg_get_viewdef('lodge_visible_asset_references'::regclass,true)")
            )
            .scalar_one()
            .strip()
            .rstrip(";")
        )
        for mutation in ("invoker", "arm"):
            savepoint = db_session.begin_nested()
            if mutation == "invoker":
                db_session.execute(
                    text("ALTER VIEW lodge_visible_asset_references SET (security_invoker=false)")
                )
            else:
                old, new = definition.rsplit("UNION ALL", 1)
                new = new[: new.index("WHERE")] + "WHERE true"
                db_session.execute(
                    text(
                        "CREATE OR REPLACE VIEW lodge_visible_asset_references "
                        "WITH (security_invoker=true) AS " + old + " UNION ALL " + new
                    )
                )
            with pytest.raises(RuntimeError, match="reference"):
                prepare_ontology_studio(operations)
            savepoint.rollback()
        prepare_ontology_studio(operations)


def test_native_owner_policy_hides_existing_preferences_from_another_member(
    admin_client, db_session, project, admin_user
):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.access.users import User
    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.members import ProjectMember
    from backend.modules.permissions.role_lookup import role_row_for_key

    reader = User(
        tenant_id=project.tenant_id,
        email=f"studio-member-{uuid.uuid4().hex}@test.local",
        display_name="Other member",
        is_active=True,
    )
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Owner policy proof",
        created_by=admin_user.id,
    )
    db_session.add_all([reader, branch])
    db_session.flush()
    role = role_row_for_key(
        db_session, key="viewer", tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.add(
        ProjectMember(
            project_id=project.id, tenant_id=project.tenant_id, user_id=reader.id, role_id=role.id
        )
    )
    db_session.commit()
    response = admin_client.patch(
        f"/api/ontology-workspaces/{project.id}", json={"settings_json": {"filter": "owner-only"}}
    )
    assert response.status_code == 200, response.text
    setting = text(
        "SELECT set_config('lodge.principal_kind',:kind,true),"
        "set_config('lodge.principal_id',:actor,true),"
        "set_config('lodge.tenant_id',:tenant,true)"
    )
    with (
        principal_scope(AccessPrincipal("user", str(admin_user.id), system_admin=True)),
        tenant_scope(project.tenant_id),
    ):
        db_session.execute(
            setting, {"kind": "user", "actor": str(admin_user.id), "tenant": str(project.tenant_id)}
        )
        own_id = db_session.execute(
            text(
                "SELECT id FROM ontology_studio_views WHERE project_id=:project AND user_id=:owner"
            ),
            {"project": project.id, "owner": admin_user.id},
        ).scalar_one()
    # A real existing row was visible to its owner in this same native connection.
    with principal_scope(AccessPrincipal("user", str(reader.id))), tenant_scope(project.tenant_id):
        db_session.execute(
            setting, {"kind": "user", "actor": str(reader.id), "tenant": str(project.tenant_id)}
        )
        assert db_session.execute(text("SELECT current_user")).scalar_one() == "lodge_app"
        assert (
            db_session.execute(
                text("SELECT count(*) FROM ontology_studio_views WHERE id=:id"), {"id": own_id}
            ).scalar_one()
            == 0
        )
        assert (
            db_session.execute(
                text("UPDATE ontology_studio_views SET settings_json='{}' WHERE id=:id"),
                {"id": own_id},
            ).rowcount
            == 0
        )
        with pytest.raises(DBAPIError), db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO ontology_studio_views(id,project_id,tenant_id,user_id,branch_id) "
                    "VALUES(:id,:project,:tenant,:owner,:branch)"
                ),
                {
                    "id": uuid.uuid4(),
                    "project": project.id,
                    "tenant": project.tenant_id,
                    "owner": admin_user.id,
                    "branch": branch.id,
                },
            )
    db_session.execute(setting, {"kind": "", "actor": "", "tenant": str(project.tenant_id)})
    assert (
        db_session.execute(
            text("SELECT count(*) FROM ontology_studio_views WHERE id=:id"), {"id": own_id}
        ).scalar_one()
        == 0
    )
