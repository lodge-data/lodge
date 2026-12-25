"""API tests for conversation creation, listing, and metadata."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation, Message
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.tests.api.agent.conversation_test_helpers import (
    auth_headers,
    install_stream_fakes,
    seed_conversation,
)

pytestmark = pytest.mark.integration


class TestConversationCreationAndMetadata:
    def test_create_returns_the_conversation(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        response = admin_client.post(
            "/api/research/conversations",
            json={"project_id": str(project.id), "title": "New chat"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["title"] == "New chat"

    def test_metadata_returns_project_for_owned_conversation(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = seed_conversation(db_session, project, admin_user)

        response = admin_client.get(f"/api/research/conversations/{conv.id}/metadata")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == str(conv.id)
        assert body["project_id"] == str(project.id)

    def test_metadata_hides_other_users_conversations(
        self,
        client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ):
        conv = seed_conversation(db_session, project, admin_user)

        response = client.get(
            f"/api/research/conversations/{conv.id}/metadata",
            headers=auth_headers(normal_user),
        )

        assert response.status_code == 404

    def test_message_list_omits_server_only_model_replay_state(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        conv = seed_conversation(db_session, project, admin_user)
        db_session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conv.id,
                role="assistant",
                content="Done.",
                metadata_json={
                    "research_events": [{"type": "done"}],
                    "full_messages": [{"role": "system", "content": "internal"}],
                    "model_session_state": {
                        "canonical_items": [{"type": "compaction", "encrypted_content": "opaque"}]
                    },
                },
            )
        )
        db_session.commit()

        response = admin_client.get(f"/api/research/conversations/{conv.id}")

        assert response.status_code == 200, response.text
        metadata = response.json()[-1]["metadata_json"]
        assert metadata == {"research_events": [{"type": "done"}]}

    def test_conversation_asset_promotion_records_uploaded_context(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = seed_conversation(db_session, project, admin_user)
        doc = Document(
            project_id=project.id,
            title="Prior audit report",
            source_path="uploads/prior-audit.pdf",
            processing_status="complete",
            chunk_count=3,
        )
        db_session.add(doc)
        db_session.commit()
        db_session.refresh(doc)

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/assets",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "display_name": "Prior audit report.pdf",
                "summary": "Uploaded audit template",
                "metadata_json": {"source": "composer_upload"},
            },
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["asset_id"] == str(doc.id)
        assert body["display_name"] == "Prior audit report.pdf"
        assert "chat attachment" in body["use_for"]
        stored = db_session.get(AgentProjectAsset, uuid.UUID(body["id"]))
        assert stored is not None
        assert stored.conversation_id == conv.id
        edge = db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == "conversation")
            .where(AssetEdge.upstream_id == conv.id)
            .where(AssetEdge.downstream_kind == "document")
            .where(AssetEdge.downstream_id == doc.id)
            .where(AssetEdge.edge_type == "generated_from")
        ).first()
        assert edge is not None
        assert edge.conversation_id == conv.id
        assert edge.created_by == admin_user.id
        assert edge.emitter_kind == "user_direct"
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["attachment"] is True
        assert edge.edge_metadata["attachment_source"] == "composer_upload"

        list_response = admin_client.get(f"/api/research/conversations/{conv.id}/assets")
        assert list_response.status_code == 200
        assert list_response.json()[0]["asset_id"] == str(doc.id)
        assert "chat attachment" in list_response.json()[0]["use_for"]

    def test_file_attachment_lineage_uses_project_tenant(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.commit()
        conv = seed_conversation(db_session, project, admin_user)
        file_asset = FileAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="apple-touch-icon.png",
            filename="apple-touch-icon.png",
            content_type="image/png",
            size_bytes=4987,
            blob_key="test/apple-touch-icon.png",
            created_by=admin_user.id,
            extra_metadata={"source": "research_chat_upload"},
        )
        db_session.add(file_asset)
        db_session.commit()
        db_session.refresh(file_asset)

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/assets",
            json={
                "asset_kind": "file",
                "asset_id": str(file_asset.id),
                "display_name": file_asset.filename,
                "summary": "Uploaded chat attachment",
                "metadata_json": {
                    "source": "research_chat_upload",
                    "filename": file_asset.filename,
                },
            },
        )

        assert response.status_code == 201, response.text
        edge = db_session.exec(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == "conversation")
            .where(AssetEdge.upstream_id == conv.id)
            .where(AssetEdge.downstream_kind == "file")
            .where(AssetEdge.downstream_id == file_asset.id)
            .where(AssetEdge.edge_type == "generated_from")
        ).one()
        assert edge.tenant_id == project.tenant_id
        assert edge.conversation_id == conv.id
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["attachment_source"] == "research_chat_upload"

    def test_conversation_asset_promotion_rejects_blank_display_name(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = seed_conversation(db_session, project, admin_user)
        doc = Document(
            project_id=project.id,
            title="Prior audit report",
            source_path="uploads/prior-audit.pdf",
            processing_status="complete",
        )
        db_session.add(doc)
        db_session.commit()

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/assets",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "display_name": "   ",
            },
        )

        assert response.status_code == 422

    def test_conversation_asset_promotion_rejects_cross_project_asset(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        conv = seed_conversation(db_session, project, admin_user)
        other_project = Project(id=uuid.uuid4(), name="Other", owner_id=admin_user.id)
        db_session.add(other_project)
        db_session.commit()
        other_doc = Document(
            project_id=other_project.id,
            title="Other report",
            source_path="uploads/other.pdf",
            processing_status="complete",
        )
        db_session.add(other_doc)
        db_session.commit()
        db_session.refresh(other_doc)

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/assets",
            json={
                "asset_kind": "document",
                "asset_id": str(other_doc.id),
                "display_name": "Other report.pdf",
            },
        )

        assert response.status_code == 404

    def test_clear_context_deletes_messages_and_goal_state(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
        session_factory,
    ):
        install_stream_fakes(monkeypatch, session_factory)
        conv = seed_conversation(db_session, project, admin_user)
        from backend.core.agent.goal_state import create_goal

        create_goal(
            db_session,
            conversation_id=conv.id,
            objective="Finish the workspace",
            token_budget=None,
        )
        conv.agent_plan_state = {"plan": [{"step": "Inspect documents", "status": "in_progress"}]}
        db_session.add(
            Message(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                conversation_id=conv.id,
                role="user",
                content="code all documents",
            )
        )
        db_session.add(
            Message(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                conversation_id=conv.id,
                role="assistant",
                content="working",
            )
        )
        db_session.add(conv)
        db_session.commit()

        response = admin_client.post(f"/api/research/conversations/{conv.id}/clear")

        assert response.status_code == 200, response.text
        assert response.json() == {"ok": True}
        db_session.expire_all()
        cleared = db_session.get(Conversation, conv.id)
        assert cleared is not None
        from backend.core.agent.goal_state import load_goal

        assert load_goal(db_session, conv.id) is None
        assert cleared.agent_plan_state is None
        messages = list(
            db_session.exec(select(Message).where(Message.conversation_id == conv.id)).all()
        )
        assert messages == []
