"""Tests for asset provenance scans."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.models.communications.conversations import Conversation
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.permissions import add_member
from backend.tests.api.apps.asset_lineage_helpers import seed_document

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_scan_redacts_another_users_conversation(
    user_client: TestClient,
    project: Project,
    db_session: Session,
    admin_user: User,
    normal_user: User,
) -> None:
    source = seed_document(db_session, project, "source.txt")
    workspace = DocumentWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Derived memo",
        content_format="docx",
        materialized_text="Derived content.",
    )
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Private conversation",
    )
    db_session.add(workspace)
    db_session.add(conversation)
    db_session.flush()
    record_edge(
        db_session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=source.id,
        downstream_kind=AssetKind.DOCUMENT_WORKSPACE,
        downstream_id=workspace.id,
        edge_type="generated_from",
        tenant_id=project.tenant_id,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_AGENT,
            user_id=admin_user.id,
            conversation_id=conversation.id,
        ),
    )
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()

    res = user_client.get(f"/api/assets/document_workspace/{workspace.id}/provenance-scan")

    assert res.status_code == 200, res.text
    assert len(res.json()["marks"]) == 1
    assert res.json()["marks"][0]["conversation_id"] is None
    assert str(conversation.id) not in res.text


def test_document_workspace_scan_reports_paragraph_coverage(
    admin_client: TestClient,
    project: Project,
    db_session: Session,
    admin_user: User,
) -> None:
    workspace = DocumentWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Claims memo",
        content_format="docx",
        materialized_text="Human paragraph.\n\nAI paragraph.\n\nUntraced paragraph.",
    )
    db_session.add(workspace)
    db_session.flush()
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Claims memo provenance",
    )
    db_session.add(conversation)
    db_session.flush()
    conversation_id = conversation.id
    record_edge(
        db_session,
        upstream_kind=AssetKind.CONVERSATION,
        upstream_id=conversation_id,
        downstream_kind=AssetKind.DOCUMENT_WORKSPACE,
        downstream_id=workspace.id,
        edge_type="generated_from",
        downstream_locator={"paragraph_id": 1},
        tenant_id=project.tenant_id,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_AGENT,
            user_id=admin_user.id,
            conversation_id=conversation_id,
            model_id="codex-test",
            tool_name="control_document_workspace",
            extra={
                "ai_provenance": {
                    "origin_class": "ai_direct",
                    "mark_type": "content",
                    "traceability": "exact",
                    "action": "append_text",
                }
            },
        ),
    )
    db_session.commit()

    res = admin_client.get(f"/api/assets/document_workspace/{workspace.id}/provenance-scan")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["summary"]["basis"] == "asset_coverage_units"
    assert body["summary"]["coverage_unit"] == "paragraph"
    assert body["summary"]["total_units"] == 3
    assert body["summary"]["ai_units"] == 1
    assert body["summary"]["unknown_units"] == 2
    assert body["summary"]["ai_percent"] == 33.3
    assert body["marks"][0]["ai_provenance"]["action"] == "append_text"
    assert body["marks"][0]["coverage_units"] == 1
    assert body["marks"][0]["conversation_id"] == str(conversation_id)


def test_spreadsheet_scan_reports_cell_coverage_and_formula_derivation(
    admin_client: TestClient,
    project: Project,
    db_session: Session,
    admin_user: User,
) -> None:
    workspace = SpreadsheetWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Risk sheet",
        data_source_kind="blank",
        state_json={
            "sheets": {
                "sheet1": {
                    "id": "sheet1",
                    "name": "Sheet1",
                    "cellData": {
                        "0": {"0": {"v": "claim"}, "1": {"v": 10}},
                        "1": {"0": {"v": "=B1*2"}},
                    },
                }
            }
        },
    )
    source = seed_document(db_session, project, "source.txt")
    db_session.add(workspace)
    db_session.flush()
    record_edge(
        db_session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=source.id,
        downstream_kind=AssetKind.SPREADSHEET_WORKSPACE,
        downstream_id=workspace.id,
        edge_type="evidence_for",
        downstream_locator={"sheet": "Sheet1", "cell_addresses": ["A1"]},
        tenant_id=project.tenant_id,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_AGENT,
            user_id=admin_user.id,
            model_id="codex-test",
            tool_name="control_spreadsheet_workspace",
            extra={
                "ai_provenance": {
                    "origin_class": "ai_direct",
                    "mark_type": "data",
                    "traceability": "exact",
                    "action": "write_cells",
                }
            },
        ),
    )
    record_edge(
        db_session,
        upstream_kind=AssetKind.SPREADSHEET_WORKSPACE,
        upstream_id=workspace.id,
        downstream_kind=AssetKind.SPREADSHEET_WORKSPACE,
        downstream_id=workspace.id,
        edge_type="derived_from",
        downstream_locator={"sheet": "Sheet1", "cell_addresses": ["A2"]},
        tenant_id=project.tenant_id,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_AGENT,
            user_id=admin_user.id,
            model_id="codex-test",
            tool_name="control_spreadsheet_workspace",
            extra={
                "ai_provenance": {
                    "origin_class": "deterministic_derived",
                    "mark_type": "formula",
                    "traceability": "exact",
                    "action": "set_formulas",
                }
            },
        ),
    )
    db_session.commit()

    res = admin_client.get(f"/api/assets/spreadsheet_workspace/{workspace.id}/provenance-scan")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["summary"]["coverage_unit"] == "cell"
    assert body["summary"]["total_units"] == 3
    assert body["summary"]["ai_units"] == 1
    assert body["summary"]["downstream_ai_units"] == 1
    assert body["summary"]["unknown_units"] == 1
