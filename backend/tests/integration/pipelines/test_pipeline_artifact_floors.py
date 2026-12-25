"""Produced file/document bytes keep input floors on their ordinary direct routes."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.runtime.artifact_access import protect_produced_artifact
from backend.modules.managed_pipelines.runtime.snapshot_capture import (
    seal_node_inputs,
    seal_node_outputs,
)
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.integration.access.test_pipeline_outbound_access import _pipeline
from backend.tests.support.guest_access import define_dimension, owner_role

pytestmark = pytest.mark.integration


def _start_step(session, project, source, current, node, nodes):
    """Seal what the step's upstream read from ``source``, then mark the step started."""
    # This node reads the current source before creating the artifact. The input
    # checkpoint, rather than the later source state, owns the artifact floor.
    from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot

    query = nodes["query"]
    query.output_assets = [
        capture_snapshot(
            session,
            project,
            query,
            query.output_assets[0],
            actor_id=project.owner_id,
            sources=[
                {"asset_kind": "entity", "asset_id": str(source.id), "properties": ["status"]}
            ],
            parents=[],
        )
    ]
    session.add(query)
    session.commit()
    seal_node_inputs(
        session, project=project, definition_node=node, run_node=current, run_nodes=nodes
    )
    current.started_at = datetime.now(timezone.utc)
    session.add(current)
    session.flush()


def _prepared(session, project, restriction):
    source = _target(session, project)
    current, node, nodes = _pipeline(session, project, source, "notification")
    keys = define_dimension(session, project, "artifact", ["approved"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["approved"]}))})
    )
    rule, grant = uuid.uuid4(), uuid.uuid4()
    actor = AccessPrincipal("user", str(project.owner_id))
    with owner_role(session):
        if restriction == "read":
            set_rule_properties(
                session, project.id, AssetKind.ENTITY, source.id, rule, {"status": requirement}
            )
        else:
            set_rule_operations(
                session,
                project.id,
                AssetKind.ENTITY,
                source.id,
                rule,
                frozenset({"export"}),
                AccessRequirements(),
                {"status": requirement},
            )
        replace_principal_grants(
            session,
            project.id,
            actor,
            source_kind="direct",
            source_id=grant,
            key_ids=[keys.keys["approved"]],
        )
    session.commit()
    _start_step(session, project, source, current, node, nodes)
    return source, current, node, nodes, keys, rule, grant


def _declassify(session, project, source, restriction, rule, grant):
    with owner_role(session):
        if restriction == "read":
            set_rule_properties(session, project.id, AssetKind.ENTITY, source.id, rule, {})
        else:
            set_rule_operations(
                session,
                project.id,
                AssetKind.ENTITY,
                source.id,
                rule,
                frozenset(),
                AccessRequirements(),
                {},
            )
        session.execute(text("UPDATE entities SET properties='{}' WHERE id=:id"), {"id": source.id})
        replace_principal_grants(
            session,
            project.id,
            AccessPrincipal("user", str(project.owner_id)),
            source_kind="direct",
            source_id=grant,
            key_ids=[],
        )
    session.commit()


@pytest.mark.parametrize("kind", ["file", "document"])
@pytest.mark.parametrize("restriction", ["read", "export"])
def test_direct_artifact_routes_preserve_old_input_floors(
    db_session, project, admin_client, monkeypatch, tmp_path, kind, restriction
):
    from backend.models.pipelines import ManagedPipelineRun
    from backend.modules.managed_pipelines.runs.finalization import (
        record_workflow_output_lineage_edge,
        stamp_run_node_locator_fields,
    )
    from backend.modules.object_storage.local import LocalFilesystemBackend

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.api.documents.get_object_storage", lambda: storage)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, current, node, nodes, keys, rule, grant = _prepared(
            db_session, project, restriction
        )
        content = b"%PDF-1.7\nOriginal protected snapshot\n%%EOF"
        blob = f"pipeline/{uuid.uuid4()}.pdf"
        if kind == "file":
            artifact = FileAsset(
                project_id=project.id,
                tenant_id=project.tenant_id,
                name="Produced",
                filename="produced.pdf",
                content_type="application/pdf",
                size_bytes=len(content),
                blob_key=blob,
                created_by=project.owner_id,
            )
        else:
            artifact = Document(
                project_id=project.id,
                tenant_id=project.tenant_id,
                title="Produced",
                source_path="produced.pdf",
                mime_type="application/pdf",
                original_blob_key=blob,
            )
        db_session.add(artifact)
        db_session.flush()
        storage.put(blob, content, content_type="application/pdf")
        asset = {"asset_kind": kind, "asset_id": str(artifact.id)}
        run = db_session.get(ManagedPipelineRun, current.run_id)
        record_workflow_output_lineage_edge(
            db_session, run, stamp_run_node_locator_fields(asset, current)
        )
        protect_produced_artifact(db_session, project, current, asset)
        db_session.commit()
        artifact_id = artifact.id
        _declassify(db_session, project, source, restriction, rule, grant)
    url = (
        f"/api/projects/{project.id}/files/{artifact_id}/content"
        if kind == "file"
        else f"/api/documents/{artifact_id}/original"
    )
    inline = admin_client.get(url)
    download = admin_client.get(url + "?download=true")
    if restriction == "read":
        assert inline.status_code == download.status_code == 404
    else:
        assert inline.status_code == 200 and inline.content == content
        assert download.status_code == 403
    with tenant_scope(project.tenant_id), principal_scope(actor), owner_role(db_session):
        replace_principal_grants(
            db_session,
            project.id,
            actor,
            source_kind="direct",
            source_id=grant,
            key_ids=[keys.keys["approved"]],
        )
    db_session.commit()
    assert admin_client.get(url).content == content
    assert admin_client.get(url + "?download=true").content == content


def test_central_completion_never_reclassifies_an_existing_reference(db_session, project):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, current, node, nodes, keys, rule, grant = _prepared(db_session, project, "read")
        # The unrelated asset was created during the run window. Mere timing and
        # an arbitrary output reference do not attest production by this step.
        unrelated = FileAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="Unrelated",
            filename="existing.pdf",
            content_type="application/pdf",
            blob_key="existing",
            created_by=project.owner_id,
        )
        db_session.add(unrelated)
        db_session.flush()
        current.status = "succeeded"
        current.output_assets = [{"asset_kind": "file", "asset_id": str(unrelated.id)}]
        seal_node_outputs(
            db_session, project=project, definition_node=node, run_node=current, run_nodes=nodes
        )
        db_session.commit()
        with owner_role(db_session):
            assert (
                db_session.scalar(
                    text("SELECT access_tuple_id FROM files WHERE id=:id"), {"id": unrelated.id}
                )
                is None
            )
            assert not db_session.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM access_requirement_contributions "
                    "WHERE target_kind='file' AND target_id=:id)"
                ),
                {"id": unrelated.id},
            )
            assert not db_session.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM asset_edges WHERE downstream_kind='file' "
                    "AND downstream_id=:id AND edge_type='produces')"
                ),
                {"id": unrelated.id},
            )


@pytest.mark.parametrize("restriction", ["read", "export"])
def test_actual_agent_document_write_retains_pipeline_input_floor(
    db_session, project, admin_client, session_factory, admin_user, restriction
):
    from fastapi import HTTPException

    from backend.core.agent.contracts import AgentInvocationContext
    from backend.core.agent.document_workspace.tool import DocumentWorkspaceControlTool
    from backend.core.auth.base import AuthUser
    from backend.models.communications.conversations import Conversation
    from backend.models.documents.workspaces import DocumentWorkspace
    from backend.modules.permissions.data_access.export_admission import require_export

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        workspace = DocumentWorkspace(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="Existing editable draft",
            materialized_text="Draft",
            created_by=project.owner_id,
        )
        db_session.add(workspace)
        db_session.commit()
        workspace_id = workspace.id
        source, current, node, nodes, keys, rule, grant = _prepared(
            db_session, project, restriction
        )
        conversation = Conversation(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=project.owner_id,
            title="Pipeline writer",
        )
        db_session.add(conversation)
        db_session.flush()
        current.node_type = "agent_run"
        current.status = "running"
        current.counts = {"conversation_id": str(conversation.id)}
        db_session.add(current)
        db_session.flush()
        tool = DocumentWorkspaceControlTool(
            session_factory,
            project.id,
            project.owner_id,
            AuthUser(
                user_id=str(admin_user.id),
                email=admin_user.email,
                display_name=admin_user.display_name,
                tenant_id=project.tenant_id,
                is_admin=True,
            ),
        )
        tool.set_invocation_context(
            AgentInvocationContext(
                conversation_id=conversation.id,
                model_id="codex-test",
                tool_name="control_document_workspace",
                tool_call_id="replace",
                turn_index=1,
                user_id=project.owner_id,
            )
        )
        tool._persist_materialized_text_with_agent_provenance(
            db_session,
            workspace,
            materialized_text="Original protected snapshot",
            action="replace_text",
            target_locator={"surface": "document_text"},
            metadata_json={},
        )
        db_session.commit()
        _declassify(db_session, project, source, restriction, rule, grant)
        if restriction == "export":
            with pytest.raises(HTTPException) as denied:
                require_export(db_session, project.id, AssetKind.DOCUMENT_WORKSPACE, workspace_id)
            assert denied.value.status_code == 403
    response = admin_client.get(f"/api/document-workspaces/{workspace_id}")
    if restriction == "read":
        assert response.status_code == 404
    else:
        assert response.status_code == 200
        assert response.json()["materialized_text"] == "Original protected snapshot"
