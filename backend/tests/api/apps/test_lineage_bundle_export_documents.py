"""Document and conversation lineage bundle export tests."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import CitationSource, record_citations
from backend.modules.permissions import add_member
from backend.tests.api.apps.lineage_bundle_export_helpers import (
    open_bundle,
    record_document_citation,
    seed_document_with_chunks,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestBundleExportDocuments:
    def test_happy_path_includes_manifest_and_content_files(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        cited = seed_document_with_chunks(
            db_session, project, "source.txt", "First paragraph.\n\nSecond paragraph."
        )
        citer = seed_document_with_chunks(
            db_session, project, "citer.txt", "This is the citing document."
        )
        record_document_citation(db_session, citer=citer, cited=cited, user_id=admin_user.id)

        res = admin_client.get(f"/api/assets/document/{cited.id}/lineage-bundle.zip")

        assert res.status_code == 200, res.text
        assert res.headers["content-type"] == "application/zip"
        assert "attachment" in res.headers["content-disposition"]

        manifest, files = open_bundle(res.content)
        assert manifest["schema"] == "lodge-lineage-bundle-v1"
        assert manifest["origin"] == {
            "kind": "document",
            "id": str(cited.id),
        }
        asset_paths = {asset["content_path"] for asset in manifest["assets"]}
        assert f"document/{cited.id}.txt" in asset_paths
        assert f"document/{citer.id}.txt" in asset_paths
        assert manifest["edge_count"] == 1
        edge = manifest["edges"][0]
        assert edge["edge_type"] == "cites"
        assert edge["emitter_kind"] == EMITTER_KIND_USER_DIRECT
        assert edge["upstream_id"] == str(cited.id)
        assert edge["downstream_id"] == str(citer.id)
        cited_body = files[f"document/{cited.id}.txt"].decode("utf-8")
        assert "First paragraph." in cited_body
        assert "Second paragraph." in cited_body

    def test_conversation_lineage_nodes_serialize_as_transcripts(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        source = seed_document_with_chunks(
            db_session,
            project,
            "trial-source.txt",
            "A trial source cited by an agent answer.",
        )
        conversation = Conversation(
            project_id=project.id,
            user_id=admin_user.id,
            title="Agent evidence readback",
        )
        db_session.add(conversation)
        db_session.commit()
        db_session.refresh(conversation)
        db_session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                role="user",
                content="Which source supports the answer?",
            )
        )
        db_session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                role="assistant",
                content="The trial source supports the answer.",
                metadata_json={
                    "research_events": [{"type": "tool_result"}],
                    "full_messages": [
                        {"role": "system", "content": "internal prompt"},
                        {"role": "assistant", "content": "The source supports the answer."},
                    ],
                    "model_session_state": {
                        "canonical_items": [{"type": "compaction", "encrypted_content": "opaque"}]
                    },
                },
            )
        )
        record_citations(
            db_session,
            target_kind=AssetKind.CONVERSATION,
            target_id=conversation.id,
            sources=[CitationSource(kind=AssetKind.DOCUMENT, id=source.id)],
            emitter=EmitterEnvelope(
                emitter_kind="agent",
                user_id=admin_user.id,
                conversation_id=conversation.id,
            ),
            expected_project_id=project.id,
        )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{source.id}/lineage-bundle.zip")

        assert res.status_code == 200, res.text
        manifest, files = open_bundle(res.content)
        entry = next(asset for asset in manifest["assets"] if asset["id"] == str(conversation.id))
        assert entry["error"] is None
        assert entry["content_path"] == f"conversation/{conversation.id}.json"
        payload = json.loads(files[entry["content_path"]].decode("utf-8"))
        assert payload["title"] == "Agent evidence readback"
        assert [message["role"] for message in payload["messages"]] == ["user", "assistant"]
        assert payload["messages"][1]["metadata"] == {
            "full_messages_omitted": True,
            "model_session_state_omitted": True,
            "research_events": [{"type": "tool_result"}],
        }

    def test_conversation_lineage_nodes_redact_for_project_member_non_owner(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        source = seed_document_with_chunks(
            db_session,
            project,
            "trial-source-member.txt",
            "A trial source cited by someone else's agent answer.",
        )
        conversation = Conversation(
            project_id=project.id,
            user_id=admin_user.id,
            title="Owner-only evidence chat",
        )
        db_session.add(conversation)
        db_session.commit()
        db_session.refresh(conversation)
        db_session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                role="assistant",
                content="Private transcript content.",
            )
        )
        record_citations(
            db_session,
            target_kind=AssetKind.CONVERSATION,
            target_id=conversation.id,
            sources=[CitationSource(kind=AssetKind.DOCUMENT, id=source.id)],
            emitter=EmitterEnvelope(
                emitter_kind="agent",
                user_id=admin_user.id,
                conversation_id=conversation.id,
            ),
            expected_project_id=project.id,
        )
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
        db_session.commit()
        # A bundle is an export, which admits only a member of the project's tenant.
        normal_user.tenant_id = project.tenant_id
        db_session.add(normal_user)
        db_session.commit()

        res = user_client.get(f"/api/assets/document/{source.id}/lineage-bundle.zip")

        assert res.status_code == 200, res.text
        manifest, files = open_bundle(res.content)
        private_entries = [
            asset for asset in manifest["assets"] if asset["id"] == str(conversation.id)
        ]
        assert all(
            not asset["accessible"] and asset["content_path"] is None for asset in private_entries
        )
        assert not any(path.startswith(f"conversation/{conversation.id}") for path in files)
        assert all(b"Private transcript content." not in content for content in files.values())
        assert all(edge["conversation_id"] is None for edge in manifest["edges"])

    def test_conversation_bundle_endpoint_is_owner_only(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        conversation = Conversation(
            project_id=project.id,
            user_id=admin_user.id,
            title="Direct bundle should not leak",
        )
        db_session.add(conversation)
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
        db_session.commit()

        res = user_client.get(f"/api/assets/conversation/{conversation.id}/lineage-bundle.zip")

        assert res.status_code == 404

    def test_depth_zero_returns_only_origin(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        cited = seed_document_with_chunks(db_session, project, "lonely.txt", "Just me.")
        citer = seed_document_with_chunks(
            db_session, project, "citer.txt", "I cite the lonely doc."
        )
        record_document_citation(db_session, citer=citer, cited=cited, user_id=admin_user.id)

        res = admin_client.get(f"/api/assets/document/{cited.id}/lineage-bundle.zip?depth=0")

        assert res.status_code == 200
        manifest, files = open_bundle(res.content)
        assert manifest["asset_count"] == 1
        assert manifest["edge_count"] == 0
        assert manifest["assets"][0]["id"] == str(cited.id)
        assert f"document/{citer.id}.txt" not in files

    def test_missing_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/assets/document/{uuid.uuid4()}/lineage-bundle.zip")
        assert res.status_code == 404
