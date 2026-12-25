"""Dynamic canonical agent reads retain their floor at subsequent actual writes."""

import asyncio
from datetime import datetime, timezone

import pytest

from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.document_workspace.tool import DocumentWorkspaceControlTool
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.communications.conversations import Conversation
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify, _prepared
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("restriction", ["read", "export"])
@pytest.mark.parametrize("target", ["document_workspace", "file"])
def test_dynamic_query_then_actual_document_write_keeps_old_floor(
    db_session,
    project,
    admin_client,
    session_factory,
    admin_user,
    restriction,
    target,
    monkeypatch,
    tmp_path,
):
    from fastapi import HTTPException

    from backend.modules.permissions.data_access.export_admission import require_export

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    from backend.modules.object_storage.local import LocalFilesystemBackend

    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, old, old_node, old_nodes, keys, rule, grant = _prepared(
            db_session, project, restriction
        )
        current = _persist_notification_run(db_session, project, config={})
        current.node_type, current.status = "agent_run", "pending"
        current.started_at = None
        db_session.add(current)
        db_session.commit()
        empty = ExecutionNode(
            node_key=current.node_key,
            node_type="agent_run",
            config={},
            dependencies=[],
            enabled=True,
        )
        seal_node_inputs(
            db_session,
            project=project,
            definition_node=empty,
            run_node=current,
            run_nodes={current.node_key: current},
        )
        conversation = Conversation(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=project.owner_id,
            title="Dynamic pipeline reader",
        )
        workspace = DocumentWorkspace(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="Derived draft",
            materialized_text="Draft",
            created_by=project.owner_id,
        )
        db_session.add(conversation)
        db_session.add(workspace)
        db_session.flush()
        current.started_at = datetime.now(timezone.utc)
        current.status = "running"
        current.counts = {"conversation_id": str(conversation.id)}
        db_session.add(current)
        db_session.commit()
        caller = AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            tenant_id=project.tenant_id,
            is_admin=True,
        )
        query = AuthorizedTool(
            QueryOntologyTool(
                session_factory, project.id, user_id=project.owner_id, auth_user=caller
            ),
            session_factory=session_factory,
            project_id=project.id,
            caller=caller,
        )
        query.set_invocation_context(
            AgentInvocationContext(
                conversation_id=conversation.id,
                model_id="codex-test",
                tool_name="query_ontology",
                tool_call_id="read",
                turn_index=1,
                user_id=project.owner_id,
            )
        )
        result = asyncio.run(
            query.execute({"name_query": source.canonical_name, "include_relationships": False})
        )
        row = next(item for item in result["entities"] if item["id"] == str(source.id))
        assert row["properties"]["status"] == "Original"
        assert row["source_refs"][0]["id"] == str(source.id)
        if target == "file":
            from backend.core.agent.agent_project_assets import record_generated_file_asset

            artifact, _, _ = record_generated_file_asset(
                db_session,
                conversation_id=conversation.id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=project.owner_id,
                content=b"%PDF-1.7\n" + row["properties"]["status"].encode() + b"\n%%EOF",
                filename="derived.pdf",
                content_type="application/pdf",
            )
            artifact_id = artifact.id
        else:
            artifact_id = workspace.id
            _write_document(
                session_factory, project, caller, conversation, db_session, workspace, row
            )
        db_session.commit()
        _declassify(db_session, project, source, restriction, rule, grant)
        if restriction == "export":
            with pytest.raises(HTTPException) as denied:
                require_export(db_session, project.id, AssetKind(target), artifact_id)
            assert denied.value.status_code == 403
    url = (
        f"/api/projects/{project.id}/files/{artifact_id}/content"
        if target == "file"
        else f"/api/document-workspaces/{artifact_id}"
    )
    response = admin_client.get(url)
    assert response.status_code == (404 if restriction == "read" else 200)
    if target == "file":
        assert admin_client.get(url + "?download=true").status_code == (
            404 if restriction == "read" else 403
        )


def _write_document(session_factory, project, caller, conversation, session, workspace, row):
    writer = DocumentWorkspaceControlTool(session_factory, project.id, project.owner_id, caller)
    writer.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name="control_document_workspace",
            tool_call_id="write",
            turn_index=1,
            user_id=project.owner_id,
        )
    )
    writer._persist_materialized_text_with_agent_provenance(
        session,
        workspace,
        materialized_text=row["properties"]["status"],
        action="replace_text",
        target_locator={"surface": "document_text"},
        metadata_json={},
    )
