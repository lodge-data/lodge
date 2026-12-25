"""A real function worker seals dynamically expanded inputs across connection pools."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.pipelines import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import function_runtime
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.integration


def test_owner_worker_function_retains_dynamic_document_input(
    owner_engine, engine, access_fixture, monkeypatch, tmp_path
):
    from backend.modules.object_storage.local import LocalFilesystemBackend

    f = access_fixture
    monkeypatch.setattr("backend.workers.runtime.get_session", lambda: Session(engine))
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as owner:
        project = owner.get(Project, f.project)
        account = owner.get(User, project.owner_id)
        account.is_admin = True
        owner.add(account)
        connector = ConnectorConfig(
            project_id=f.project,
            tenant_id=f.tenant,
            connector_type="google_drive",
            credentials_encrypted="unused",
        )
        owner.add(connector)
        owner.flush()
        document = Document(
            project_id=f.project,
            tenant_id=f.tenant,
            title="Protected input",
            source_path="input.txt",
            connector_config_id=connector.id,
        )
        owner.add(document)
        owner.flush()
        # Use the same canonical read requirement as an ordinary document route.
        from backend.modules.permissions.data_access.store import intern_requirements
        from backend.modules.permissions.data_access.tuples import (
            AccessRequirements,
            ScopeRequirement,
        )

        requirement = intern_requirements(
            owner,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        owner.execute(
            text("UPDATE documents SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": document.id},
        )
        replace_principal_grants(
            owner,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first],
        )
        node = _persist_notification_run(owner, project, config={})
        owner.execute(text("SET ROLE NONE"))
        run = owner.get(ManagedPipelineRun, node.run_id)
        run.input_fingerprints = {"reprocess_all_documents": True}
        owner.add(run)
        function = Function(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Input export",
            source_code="def run(context):\n    return {'outputs': [{'asset_kind': 'file', "
            "'filename': 'result.txt', 'content_type': 'text/plain', "
            "'content': context['inputs'][0]['display_name']}]}\n",
            created_by=project.owner_id,
            approved_by=project.owner_id,
            approved_at=datetime.now(timezone.utc),
            package_requirements=[],
        )
        owner.add(function)
        owner.flush()
        node.node_type, node.status = "function_run", "pending"
        node.started_at = None
        owner.add(node)
        owner.commit()
        upstream = type(
            "Upstream",
            (),
            {"output_assets": [{"asset_kind": "ingestion_job", "connector_id": str(connector.id)}]},
        )()
        definition = ExecutionNode(
            node_key=node.node_key,
            node_type="function_run",
            config={"function_id": str(function.id)},
            dependencies=[{"node_key": "sync"}],
            enabled=True,
        )
        # The declared graph contains no document asset reference. The real
        # hydration expands the connector and must append that exact source.
        empty = ExecutionNode(
            node_key=node.node_key,
            node_type="function_run",
            config={},
            dependencies=[],
            enabled=True,
        )
        seal_node_inputs(
            owner,
            project=project,
            definition_node=empty,
            run_node=node,
            run_nodes={node.node_key: node},
        )
        function_runtime.dispatch_function_node(
            owner,
            project=project,
            definition_node=definition,
            run_node=node,
            run_nodes={"sync": upstream},
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        assert node.status == "succeeded"
        output = owner.get(FileAsset, uuid.UUID(node.output_assets[0]["asset_id"]))
        assert storage.get(output.blob_key) == b"Protected input"
        replace_principal_grants(
            owner, f.project, f.principal, source_kind="direct", source_id=f.project, key_ids=[]
        )
        owner.commit()
        from sqlalchemy.exc import DBAPIError

        with Session(engine) as reader, pytest.raises(DBAPIError) as denied:
            reader.execute(
                text("SELECT lodge_admitted_tuple_evidence(:p,'file',:id,'read',NULL)"),
                {"p": f.project, "id": output.id},
            ).all()
        assert denied.value.orig.pgcode == "42501"
        owner.execute(
            text("DELETE FROM asset_edges WHERE created_by=:actor"), {"actor": project.owner_id}
        )
        owner.delete(output)
        owner.commit()
