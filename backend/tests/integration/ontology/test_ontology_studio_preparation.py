"""Native database boundaries and repeatable Studio schema preparation."""

import uuid

import pytest

from backend.tests.api.ontology.test_ontology_studio_preparation import (
    operations_before_later_studio_indexes,
)

pytestmark = pytest.mark.integration


def test_preparation_repeats_without_erasing_preferences(db_session, project, admin_user):
    from sqlalchemy import text

    from backend.migrations.ontology_studio_prepare import prepare_ontology_studio
    from backend.tests.support.owner_privileges import schema_owner

    identifier = uuid.uuid4()
    with schema_owner(db_session):
        db_session.execute(
            text(
                "INSERT INTO ontology_studio_views(id,project_id,tenant_id,user_id,settings_json) "
                "VALUES(:id,:project,:tenant,:user,CAST(:settings AS jsonb))"
            ),
            {
                "id": identifier,
                "project": project.id,
                "tenant": project.tenant_id,
                "user": admin_user.id,
                "settings": '{"filter":"retained preference"}',
            },
        )
        operations = operations_before_later_studio_indexes(db_session)
        prepare_ontology_studio(operations)
        prepare_ontology_studio(operations)
        definition = db_session.execute(
            text("SELECT pg_get_viewdef('public.lodge_visible_asset_references'::regclass,true)")
        ).scalar_one()
        assert definition.count("'ontology_studio'::text") == 1
        assert db_session.execute(
            text("SELECT settings_json FROM ontology_studio_views WHERE id=:id"),
            {"id": identifier},
        ).scalar_one() == {"filter": "retained preference"}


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


def test_prepared_schema_keeps_legacy_workspace_consumers(
    admin_client, db_session, project, admin_user, async_redis
):
    from backend.models.workspaces.ontology import OntologyWorkspace
    from backend.tests.api.apps.test_library_my_files_api import _authenticate

    _authenticate(admin_client, admin_user)
    base = f"/api/projects/{project.id}/library"
    mine = admin_client.get(base + "/my-files")
    assert mine.status_code == 200, mine.text
    folder = mine.json()["id"]
    retained = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Retained private view",
        created_by=admin_user.id,
        settings_json={"active_section": "schema"},
    )
    db_session.add(retained)
    db_session.commit()
    legacy = str(retained.id)
    for path in (
        base + "/folders/root/children",
        base + f"/folders/{folder}/children",
        base + "/tree",
        base + "/recent",
        base + "/search?q=workspace",
    ):
        response = admin_client.get(path)
        assert response.status_code == 200, (path, response.text)
    private = admin_client.get(base + f"/folders/{folder}/children").json()
    assert not any(item["id"] == legacy for item in private["items"]), private
    opened = admin_client.get(f"/api/ontology-workspaces/{legacy}")
    assert opened.status_code == 200, opened.text
    assert opened.json()["id"] == str(project.id)
    assert opened.json()["settings_json"] == {"active_section": "schema"}
    db_session.expire_all()
    assert db_session.get(OntologyWorkspace, retained.id).name == "Retained private view"
    for suffix in ("lineage", "lineage-bundle.zip"):
        response = admin_client.get(f"/api/assets/ontology_workspace/{legacy}/{suffix}")
        assert response.status_code == 200, (suffix, response.text)
    snapshot = admin_client.post(
        "/api/workspace-snapshots",
        json={"workspace_kind": "ontology", "workspace_id": legacy, "state": {"section": "schema"}},
    )
    assert snapshot.status_code == 201, snapshot.text
    history = admin_client.get(
        "/api/workspace-snapshots", params={"workspace_kind": "ontology", "workspace_id": legacy}
    )
    assert history.status_code == 200, history.text
    assert history.json()[0]["state"] == {"section": "schema"}
    conversation = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={"workspace_kind": "ontology", "workspace_id": legacy, "project_id": str(project.id)},
    )
    assert conversation.status_code == 201, conversation.text
