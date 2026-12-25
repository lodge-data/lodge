from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformKind
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = pytest.mark.integration


def test_transform_source_edit_can_update_inputs_atomically(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    table = DataTable(
        project_id=project.id,
        display_name="Contacts",
        pg_table_name="data_abcd1234_contacts",
        columns=[{"name": "id", "type": "INTEGER"}],
        row_count=1,
        status="active",
    )
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Join transform",
        kind=TransformKind.PYTHON.value,
        source_code="def transform(inputs):\n    return inputs['old_name']\n",
        inputs=[],
        created_by=admin_user.id,
    )
    db_session.add(table)
    db_session.add(transform)
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "transform",
            "control_tool": "control_transform_workspace",
            "payload": {
                "action": "replace_source",
                "transform_id": str(transform.id),
                "source": "def transform(inputs):\n    return inputs['contacts']\n",
                "inputs": [
                    {"kind": "datatable", "id": str(table.id), "name": "contacts"},
                ],
            },
        },
    )

    assert result["transform"]["inputs"] == [
        {"kind": "datatable", "id": str(table.id), "name": "contacts"}
    ]
    db_session.refresh(transform)
    assert transform.source_code == "def transform(inputs):\n    return inputs['contacts']\n"
    assert transform.inputs == [{"kind": "datatable", "id": str(table.id), "name": "contacts"}]
