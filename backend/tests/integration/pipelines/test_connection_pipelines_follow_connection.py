"""Migration 0767 moves a connection's pipeline out of its creator's My files."""

import importlib.util
import uuid
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.projects.projects import Project
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID


def _migration():
    path = (
        Path(__file__).parents[3]
        / "migrations/versions/0767_connection_pipelines_follow_connection.py"
    )
    spec = importlib.util.spec_from_file_location("connection_pipelines_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _connection_pipeline(session: Session, project: Project, user: User, name: str):
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="asana",
        display_name=name,
        status="active",
        config_json={"project_ids": ["1"]},
        credentials_encrypted=encrypt_credentials({"access_token": "fixture"}),
    )
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"{name} pipeline",
        created_by=user.id,
        updated_by=user.id,
        owner_id=user.id,
    )
    session.add_all([connector, definition])
    session.flush()
    session.add(
        ManagedPipelineNode(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            node_key="sync_connector",
            node_type="connector_sync",
            display_name=f"Sync {name}",
            config={"connector_id": str(connector.id)},
        )
    )
    session.flush()
    return connector, definition


def _place(connection, project_id, kind, asset_id, folder_id, placed_by) -> None:
    connection.execute(
        text(
            "INSERT INTO asset_folder_placements "
            "(tenant_id, project_id, asset_kind, logical_asset_id, folder_id, placed_by) "
            "VALUES (:tenant, :project, :kind, :asset, :folder, :by) "
            "ON CONFLICT (project_id, asset_kind, logical_asset_id) "
            "DO UPDATE SET folder_id = EXCLUDED.folder_id"
        ),
        {
            "tenant": DEFAULT_TEST_TENANT_ID,
            "project": project_id,
            "kind": kind,
            "asset": asset_id,
            "folder": folder_id,
            "by": placed_by,
        },
    )


def _folder_of(connection, project_id, definition_id):
    return connection.execute(
        text(
            "SELECT folder_id FROM asset_folder_placements WHERE project_id = :project "
            "AND asset_kind = 'workflow_automation' AND logical_asset_id = :asset"
        ),
        {"project": project_id, "asset": definition_id},
    ).scalar_one()


def _private_sharing(connection, project_id, definition_id) -> int:
    return connection.execute(
        text(
            "SELECT count(*) FROM access_requirement_contributions WHERE project_id = :project "
            "AND target_kind = 'workflow_automation' AND target_id = :asset "
            "AND source_kind = 'direct' AND tuple_id IS NOT NULL"
        ),
        {"project": project_id, "asset": definition_id},
    ).scalar_one()


def test_connection_pipelines_leave_my_files_and_other_pipelines_stay(owner_engine, monkeypatch):
    migration = _migration()
    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            session = Session(bind=connection)
            user = User(
                email=f"{uuid.uuid4().hex}@test.local",
                display_name="Selma",
                is_active=True,
                tenant_id=DEFAULT_TEST_TENANT_ID,
            )
            session.add(user)
            session.flush()
            project = Project(
                id=uuid.uuid4(), tenant_id=DEFAULT_TEST_TENANT_ID, name="Acme", owner_id=user.id
            )
            session.add(project)
            session.flush()
            _, connection_pipeline = _connection_pipeline(session, project, user, "Asana")
            own_pipeline = ManagedPipelineDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="Selma's own pipeline",
                created_by=user.id,
                updated_by=user.id,
                owner_id=user.id,
            )
            session.add(own_pipeline)
            session.flush()

            root = connection.execute(
                text("SELECT lodge_private.project_root_folder(:p)"), {"p": project.id}
            ).scalar_one()
            personal = connection.execute(
                text("SELECT lodge_private.personal_folder(:p, :u)"),
                {"p": project.id, "u": user.id},
            ).scalar_one()
            for definition in (connection_pipeline, own_pipeline):
                _place(
                    connection, project.id, "workflow_automation", definition.id, personal, user.id
                )
            assert _private_sharing(connection, project.id, connection_pipeline.id) == 1

            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            migration.upgrade()

            # The connection's pipeline is now in the project, open to its members.
            assert _folder_of(connection, project.id, connection_pipeline.id) == root
            assert _private_sharing(connection, project.id, connection_pipeline.id) == 0
            # A pipeline with no connection sync step stays in its owner's My files.
            assert _folder_of(connection, project.id, own_pipeline.id) == personal
            assert _private_sharing(connection, project.id, own_pipeline.id) == 1

            # Running it again changes nothing.
            migration.upgrade()
            assert _folder_of(connection, project.id, connection_pipeline.id) == root
        finally:
            transaction.rollback()
