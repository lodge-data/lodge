from __future__ import annotations

import asyncio
import uuid

import pytest

from backend.core.agent.context import build_tool_registry
from backend.core.agent.registry import ConversationContext
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.integration


def test_registry_exposes_document_inventory_without_embedder(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    document = Document(
        project_id=project.id,
        title="Prior audit report",
        source_path="uploads/prior-audit.pdf",
        mime_type="application/pdf",
        processing_status="pending_embedding",
        processing_error="Embedding provider not configured",
        original_blob_key="documents/prior-audit.pdf",
    )
    db_session.add(document)
    db_session.commit()

    registry, data_sources = build_tool_registry(
        project.id,
        admin_user.id,
        uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=auth_user(admin_user),
    )
    tools = registry.manifest(ConversationContext())
    tool_by_name = {tool.name(): tool for tool in tools}

    assert "inspect_web_image" in tool_by_name
    assert "list_asset_avatars" in tool_by_name
    assert "list_documents" in tool_by_name
    assert "search_documents" not in tool_by_name
    assert "get_chunk_context" not in tool_by_name
    assert not any(source["type"] == "conversation_assets" for source in data_sources)

    result = asyncio.run(tool_by_name["list_documents"].execute({}))

    assert result["total"] == 1
    assert result["documents"] == [
        {
            "id": str(document.id),
            "title": "Prior audit report",
            "mime_type": "application/pdf",
            "chunk_count": 0,
            "processing_status": "pending_embedding",
            "processing_error": "Embedding provider not configured",
            "has_original_blob": True,
        }
    ]
