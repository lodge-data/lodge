from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("connector_alias", ["http", "http_api", "rest", "rest_api"])
def test_http_connector_aliases_create_configurable_canonical_connector(
    connector_alias: str,
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conversation,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "create_connector",
                "connector_type": connector_alias,
                "display_name": f"KenPom {connector_alias}",
                "config": {
                    "dataset_url": "https://kenpom.com/api.php?endpoint=teams&y=2026",
                    "data_format": "json",
                    "output_table_name": "kenpom_teams",
                    "primary_key": ["TeamID"],
                    "auth_type": "bearer",
                },
                "credentials": {},
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_connector_created", result
    assert result["connector"]["connector_type"] == "http_dataset"
    assert result["connector"]["status"] == "configuration_required"
    assert result["connector"]["requires_credentials"] is True
    connector = db_session.get(
        ConnectorConfig,
        uuid.UUID(result["connector"]["id"]),
    )
    assert connector is not None
    assert connector.connector_type == "http_dataset"
