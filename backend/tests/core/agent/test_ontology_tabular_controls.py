"""Agent tabular ingest controls: DataTable -> live ontology.

Pins the gap that stalled the Wisconsin digital-twin engagement: the
agent's ontology control could define schema but had no way to
profile a table, author a mapping contract, or materialize live
entities - so world state never existed. These tests drive the full
profile -> create_table_mapping -> materialize -> list flow through
the control tool against the same service layer the admin UI uses.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlmodel import Session, select

import backend.modules.ontology.tabular_mapping as tabular_service
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
)
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _complete_queued_materialization,
)
from backend.tests.support.materialization_dispatch import dispatches as dispatches  # noqa: F401
from backend.tests.support.row_stream_helpers import fake_open_row_stream
from backend.workers import tabular_mapping_purge as purge_worker

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]

_ROWS = [
    {"vendor_id": "V1", "vendor_name": "Northgate Security", "service": "security"},
    {"vendor_id": "V2", "vendor_name": "Larkspur Catering", "service": "catering"},
    {"vendor_id": "V3", "vendor_name": "Fieldstone Medical", "service": "medical"},
]


def _run(tool: OntologyWorkspaceControlTool, payload: dict[str, Any]) -> Any:
    return asyncio.run(tool.execute(payload))


def _control_tool(
    session_factory, db_session: Session, project: Project, user: User
) -> OntologyWorkspaceControlTool:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ontology Studio",
        created_by=user.id,
    )
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="Tabular ingest test",
    )
    db_session.add(workspace)
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(workspace)
    db_session.refresh(conversation)
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=user.id,
        auth_user=auth_user(user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=user.id,
        )
    )
    return tool


def _vendors_table(db_session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="vendors",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "vendor_id", "type": "TEXT"},
            {"name": "vendor_name", "type": "TEXT"},
            {"name": "service", "type": "TEXT"},
        ],
        row_count=len(_ROWS),
        source_filename="vendors.csv",
        pk_columns=["vendor_id"],
    )
    db_session.add(table)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="vendor",
            display_name="Vendor",
            properties=[],
        )
    )
    db_session.commit()
    db_session.refresh(table)
    return table


@pytest.fixture
def patched_rows(monkeypatch: pytest.MonkeyPatch):

    monkeypatch.setattr(
        tabular_service,
        "open_row_stream",
        fake_open_row_stream(list(_ROWS)),
    )


def test_agent_can_materialize_world_from_a_table(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    patched_rows,
    dispatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _vendors_table(db_session, project)
    tool = _control_tool(session_factory, db_session, project, admin_user)

    profile = _run(tool, {"action": "profile_table", "datatable_id": str(table.id)})
    assert "error" not in profile, profile
    assert profile["row_count"] == len(_ROWS)
    assert {column["name"] for column in profile["column_profiles"]} == {
        "vendor_id",
        "vendor_name",
        "service",
    }

    mapping = _run(
        tool,
        {
            "action": "create_table_mapping",
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "vendor",
                "identity_columns": ["vendor_id"],
                "aggregation": "row_per_entity",
                "name_column": "vendor_name",
                "property_mappings": [
                    {"column": "service", "property": "service"},
                ],
            },
        },
    )
    assert "error" not in mapping, mapping
    assert mapping["status"] == "active"
    assert mapping["entity_type"] == "vendor"

    run = _run(
        tool,
        {"action": "materialize_table_mapping", "mapping_id": mapping["mapping_id"]},
    )
    assert "error" not in run, run
    assert run["_provenance"]["emitted"] is True
    assert run["status"] == "queued"
    assert run["stage"] == "queued"
    assert run["stage_progress"]["processed"] == 0
    assert run["stage_progress"]["total"] == len(_ROWS)
    assert run["entity_count"] == 0
    assert run["failed_row_count"] == 0
    assert dispatches == [{"run_id": run["run_id"], "project_branch_id": None}]
    queued = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(run["run_id"]))
    assert not queued.execution_options.get("include_inferred_relationships")

    executed = _complete_queued_materialization(
        db_session, uuid.UUID(run["run_id"]), session_factory, monkeypatch
    )
    assert executed.status == "completed"
    assert executed.entity_count == len(_ROWS)

    live = list(
        db_session.exec(
            select(Entity).where(
                Entity.project_id == project.id,
                Entity.entity_type == "vendor",
            )
        ).all()
    )
    assert {entity.canonical_name for entity in live} == {
        "Northgate Security",
        "Larkspur Catering",
        "Fieldstone Medical",
    }
    assert all(entity.project_branch_id is None for entity in live)

    listing = _run(tool, {"action": "list_table_mappings"})
    assert listing["count"] == 1
    assert listing["mappings"][0]["latest_run"]["entity_count"] == len(_ROWS)


def test_create_table_mapping_surfaces_validator_errors(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    patched_rows,
) -> None:
    table = _vendors_table(db_session, project)
    tool = _control_tool(session_factory, db_session, project, admin_user)

    result = _run(
        tool,
        {
            "action": "create_table_mapping",
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "vendor",
                "identity_columns": ["vendor_id"],
                "aggregation": "not_a_real_mode",
                "name_column": "vendor_name",
            },
        },
    )
    assert "error" in result
    assert "aggregation" in result["error"]


def test_tabular_actions_require_admin(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    table = _vendors_table(db_session, project)
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=None,
        auth_user=None,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=None,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=None,
        )
    )
    result = asyncio.run(tool.execute({"action": "profile_table", "datatable_id": str(table.id)}))
    # Refused for want of an authenticated caller, before the role ladder is
    # consulted at all: effective_role only compares tenants when handed an
    # AuthUser, so authorization must never be evaluated without one.
    assert result == {
        "error": ("authenticated user context is required to operate the Data Map control surface")
    }


def test_agent_exposes_worker_backed_mapping_purge_preview(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    patched_rows,
    dispatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _vendors_table(db_session, project)
    tool = _control_tool(session_factory, db_session, project, admin_user)

    mapping = _run(
        tool,
        {
            "action": "create_table_mapping",
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "vendor",
                "identity_columns": ["vendor_id"],
                "aggregation": "row_per_entity",
                "name_column": "vendor_name",
                "property_mappings": [
                    {"column": "service", "property": "service"},
                ],
            },
        },
    )
    assert "error" not in mapping, mapping
    run = _run(
        tool,
        {"action": "materialize_table_mapping", "mapping_id": mapping["mapping_id"]},
    )
    assert run["status"] == "queued"
    _complete_queued_materialization(
        db_session, uuid.UUID(run["run_id"]), session_factory, monkeypatch
    )

    retired = _run(
        tool,
        {
            "action": "retire_table_mapping",
            "mapping_id": mapping["mapping_id"],
            "confirm_retire": [mapping["name"]],
        },
    )
    assert retired["status"] == "retired"
    dispatched: list[str] = []
    monkeypatch.setattr(
        purge_worker.run_tabular_mapping_purge_actor,
        "send",
        dispatched.append,
    )
    preview = _run(
        tool,
        {
            "action": "preview_table_mapping_purge",
            "mapping_id": mapping["mapping_id"],
        },
    )
    assert "error" not in preview, preview
    assert preview["status"] == "queued"
    assert preview["dry_run"] is True
    assert dispatched == [preview["run_id"]]
    stored = db_session.get(TabularOntologyMappingPurgeRun, uuid.UUID(preview["run_id"]))
    assert stored is not None
    stored.status = "completed"
    stored.stage = "completed"
    stored.completed_at = utcnow()
    stored.counts = {"entities_archived": 3, "relationships_deleted": 0}
    db_session.add(stored)
    db_session.commit()

    purge = _run(
        tool,
        {
            "action": "purge_table_mapping",
            "mapping_id": mapping["mapping_id"],
            "run_id": preview["run_id"],
            "confirm_purge": mapping["name"],
        },
    )
    assert "error" not in purge, purge
    destructive = db_session.get(
        TabularOntologyMappingPurgeRun,
        uuid.UUID(purge["run_id"]),
    )
    assert destructive is not None
    assert destructive.preview_run_id == stored.id
    assert dispatched == [preview["run_id"], purge["run_id"]]

    live = [
        entity
        for entity in db_session.exec(
            select(Entity).where(
                Entity.project_id == project.id,
                Entity.entity_type == "vendor",
            )
        ).all()
        if entity.archived_at is None
    ]
    assert len(live) == len(_ROWS)


def test_retire_table_mapping_without_purge_keeps_entities(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    patched_rows,
    dispatches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _vendors_table(db_session, project)
    tool = _control_tool(session_factory, db_session, project, admin_user)
    mapping = _run(
        tool,
        {
            "action": "create_table_mapping",
            "datatable_id": str(table.id),
            "mapping_config": {
                "entity_type": "vendor",
                "identity_columns": ["vendor_id"],
                "aggregation": "row_per_entity",
                "name_column": "vendor_name",
                "property_mappings": [{"column": "service", "property": "service"}],
            },
        },
    )
    assert "error" not in mapping, mapping
    run = _run(
        tool,
        {"action": "materialize_table_mapping", "mapping_id": mapping["mapping_id"]},
    )
    _complete_queued_materialization(
        db_session, uuid.UUID(run["run_id"]), session_factory, monkeypatch
    )

    retired = _run(
        tool,
        {
            "action": "retire_table_mapping",
            "mapping_id": mapping["mapping_id"],
            "confirm_retire": [mapping["name"]],
        },
    )
    assert "error" not in retired, retired
    assert retired["status"] == "retired"

    row = db_session.get(TabularOntologyMapping, uuid.UUID(mapping["mapping_id"]))
    db_session.refresh(row)
    assert row.status == "retired"
    live = [
        entity
        for entity in db_session.exec(
            select(Entity).where(
                Entity.project_id == project.id,
                Entity.entity_type == "vendor",
            )
        ).all()
        if entity.archived_at is None
    ]
    assert len(live) == len(_ROWS)
