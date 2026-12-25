"""Migration 0842 moves ``espn_basketball`` connections, tables and pipelines to ``espn``."""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinitionVersion,
    ManagedPipelineNode,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.definitions.state import graph_fingerprint, write_version
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration

migration = importlib.import_module("backend.migrations.versions.0842_espn_connector")


@pytest.fixture
def owner(owner_engine) -> Iterator[tuple[Session, ConnectorConfig, User]]:
    """A connection on the schema owner, as migrations run, rolled back afterwards."""

    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            session = Session(bind=connection)
            user = User(
                email=f"{uuid.uuid4().hex}@test.local",
                display_name="Mark",
                is_active=True,
                tenant_id=DEFAULT_TEST_TENANT_ID,
            )
            session.add(user)
            session.flush()
            project = Project(
                id=uuid.uuid4(), tenant_id=DEFAULT_TEST_TENANT_ID, name="BIOS", owner_id=user.id
            )
            session.add(project)
            session.flush()
            connector = ConnectorConfig(
                tenant_id=DEFAULT_TEST_TENANT_ID,
                project_id=project.id,
                connector_type="espn_basketball",
                display_name="ESPN",
                status="active",
                config_json={},
                credentials_encrypted=encrypt_credentials({}),
            )
            session.add(connector)
            session.flush()
            yield session, connector, user
        finally:
            transaction.rollback()


def _table(session: Session, connector: ConnectorConfig, source_path: str) -> DataTable:
    table = create_table_from_dataframe(
        session=session,
        project_id=connector.project_id,
        display_name=f"t {uuid.uuid4().hex[:6]}",
        df=pd.DataFrame({"game_id": ["1"]}),
    )
    table.connector_config_id = connector.id
    table.source_path = source_path
    session.add(table)
    session.flush()
    return table


def _old_pipeline(session: Session, connector: ConnectorConfig, user) -> tuple:
    definition = ManagedPipelineDefinition(
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        name="Game video",
        created_by=user.id,
        updated_by=user.id,
        owner_id=user.id,
    )
    session.add(definition)
    session.flush()
    node = ManagedPipelineNode(
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        definition_id=definition.id,
        node_key="plays",
        node_type="connector_sync",
        display_name="Plays",
        config={
            "connector_id": str(connector.id),
            "connector_type": "espn_basketball",
            "connector_config": {
                "seed_mode": "list",
                "seed_items": [{"$trigger": "espn_event_id"}],
                "league": "womens-college-basketball",
            },
        },
    )
    session.add(node)
    session.flush()
    version = write_version(
        session,
        definition=definition,
        nodes=[node],
        triggers=[],
        actor_id=user.id,
        change_reason="create",
    )
    session.flush()
    return node, version


def test_old_connection_tables_and_pipeline_move_to_espn_and_back(owner) -> None:
    db_session, connector, admin_user = owner
    connector.config_json = {
        "seed_mode": "list",
        "seed_items": ["400000001"],
        "teams_table_name": "teams",
    }
    db_session.add(connector)
    db_session.flush()
    plays = _table(db_session, connector, "espn_basketball:plays")
    games = _table(db_session, connector, "espn_basketball:games")
    teams = _table(db_session, connector, "espn_basketball:teams:mens-college-basketball")
    node, version = _old_pipeline(db_session, connector, admin_user)
    bind = db_session.connection()

    migration._migrate(bind, forward=True)
    migration._migrate(bind, forward=True)  # a re-run finds nothing left to move
    db_session.expire_all()

    assert connector.connector_type == "espn"
    assert connector.config_json["league"] == "basketball/mens-college-basketball"
    assert [db_session.get(DataTable, t.id).source_path for t in (plays, games, teams)] == [
        "espn:plays:basketball",
        "espn:games",
        "espn:teams:basketball/mens-college-basketball",
    ]
    node_config = db_session.get(ManagedPipelineNode, node.id).config
    assert node_config["connector_type"] == "espn"
    assert node_config["connector_config"]["league"] == "basketball/womens-college-basketball"
    assert node_config["connector_config"]["seed_items"] == [{"$trigger": "espn_event_id"}]
    stored = db_session.get(ManagedPipelineDefinitionVersion, version.id)
    assert stored.snapshot["nodes"][0]["config"] == node_config
    assert stored.graph_fingerprint == graph_fingerprint(stored.snapshot)

    migration._migrate(bind, forward=False)
    db_session.expire_all()

    assert connector.connector_type == "espn_basketball"
    assert connector.config_json == {
        "seed_mode": "list",
        "seed_items": ["400000001"],
        "teams_table_name": "teams",
        "league": "mens-college-basketball",
    }
    assert [db_session.get(DataTable, t.id).source_path for t in (plays, games, teams)] == [
        "espn_basketball:plays",
        "espn_basketball:games",
        "espn_basketball:teams:mens-college-basketball",
    ]
    back = db_session.get(ManagedPipelineNode, node.id).config
    assert back["connector_type"] == "espn_basketball"
    assert back["connector_config"]["league"] == "womens-college-basketball"


def test_downgrade_refuses_connections_the_old_type_cannot_read(owner) -> None:
    db_session, connector, _ = owner
    connector.connector_type = "espn"
    connector.config_json = {
        "league": "football/nfl",
        "seed_mode": "dates",
        "start_date": "2026-11-01",
        "end_date": "2026-11-03",
    }
    db_session.add(connector)
    db_session.flush()

    with pytest.raises(
        RuntimeError,
        match=f"connection {connector.id} \\(league football/nfl, "
        "the dates games source, start_date, end_date\\)",
    ):
        migration._migrate(db_session.connection(), forward=False)
    assert (
        db_session.scalars(
            select(ConnectorConfig.connector_type).where(ConnectorConfig.id == connector.id)
        ).one()
        == "espn"
    )


def test_downgrade_names_a_rosters_table_the_old_type_cannot_write() -> None:
    reason = migration._old_type_cannot_read(
        {"league": "basketball/mens-college-basketball", "rosters_table_name": "rosters"}
    )
    assert reason == "rosters_table_name"
