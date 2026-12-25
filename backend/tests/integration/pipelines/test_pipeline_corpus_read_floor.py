"""Corpus summaries keep requirements of the actual counted source documents."""

import asyncio
import uuid

import pytest

from backend.core.agent.agent_project_assets import record_generated_file_asset
from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.corpus_profile_tool import CorpusProfileTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document, DocumentChunk
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.contributions import set_source_contributions
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.agent.test_pipeline_agent_sql_floors import _agent
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration


def test_actual_corpus_summary_to_file_retains_old_document_read_floor(
    db_session, project, admin_user, admin_client, session_factory, monkeypatch, tmp_path
):
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        _, original, conversation, node, keys, rule, grant = _agent(
            db_session, project, admin_user, session_factory, "read"
        )
        document = Document(
            project_id=project.id,
            tenant_id=project.tenant_id,
            title="Private source",
            source_path="source.txt",
        )
        db_session.add(document)
        db_session.flush()
        db_session.add(
            DocumentChunk(
                document_id=document.id,
                tenant_id=project.tenant_id,
                chunk_index=0,
                content="Original secret source text",
            )
        )
        classification = uuid.uuid4()
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["approved"]}))})
        )
        with owner_role(db_session):
            set_source_contributions(
                db_session,
                project.id,
                source_kind="direct",
                source_id=classification,
                contributions=[(AssetKind.DOCUMENT, document.id, requirement)],
            )
        db_session.commit()
        caller = AuthUser(
            user_id=str(project.owner_id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        )
        tool = AuthorizedTool(
            CorpusProfileTool(session_factory, project.id),
            session_factory=session_factory,
            project_id=project.id,
            caller=caller,
        )
        tool.set_invocation_context(
            AgentInvocationContext(
                conversation_id=conversation.id,
                tool_name="get_corpus_profile",
                tool_call_id="profile",
                model_id="codex-test",
                turn_index=1,
                user_id=project.owner_id,
            )
        )
        result = asyncio.run(tool.execute({}))
        assert result["documents"]["text_characters"] == len("Original secret source text")
        file, _, _ = record_generated_file_asset(
            db_session,
            conversation_id=conversation.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            content=b"%PDF-1.7\nPrivate source has 27 chars\n%%EOF",
            filename="profile.pdf",
            content_type="application/pdf",
        )
        db_session.commit()
        identity = file.id
        with owner_role(db_session):
            set_source_contributions(
                db_session,
                project.id,
                source_kind="direct",
                source_id=classification,
                contributions=[(AssetKind.DOCUMENT, document.id, None)],
            )
        _declassify(db_session, project, original, "read", rule, grant)
    assert (
        admin_client.get(f"/api/projects/{project.id}/files/{identity}/content").status_code == 404
    )
