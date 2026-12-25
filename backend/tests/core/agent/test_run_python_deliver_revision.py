"""Revise-in-place delivery for ``run_python`` ``deliver_file``.

Pins the enterprise revision contract:

- Re-delivering a filename already delivered in the same conversation
  revises the existing FileAsset (same id, new blob, bumped version)
  and updates — not duplicates — its AgentProjectAsset attachment.
- Prior content stays recoverable: each revision snapshots the previous
  FileAsset state into the generic AssetVersion store and leaves the
  prior blob untouched at its old key.
- ``deliver_as_new=True`` forces a fresh asset on a filename match.
- A different filename, a different conversation, or a non-agent-
  generated asset with the same filename always creates a new asset.
- The revision writes an ``edited_from`` lineage edge with an explicit
  agent emitter envelope and returns a provenance marker.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager
from hashlib import sha256

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.run_python.provenance_records import (
    data_provenance_path,
    record_document_verified,
)
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.run_python.tool import RunPythonTool
from backend.core.files import create_file_asset
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.versions.core.service import list_versions

pytestmark = pytest.mark.unit


def _conversation(db_session: Session, project: Project, user: User) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="Revision test",
    )
    db_session.add(conversation)
    db_session.flush()
    return conversation


def _tool(
    db_session: Session,
    project: Project,
    user: User,
    conversation: Conversation,
    *,
    turn_index: int = 1,
) -> RunPythonTool:
    @contextmanager
    def session_factory():
        yield db_session

    tool = RunPythonTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=user.id,
        auth_user=None,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id=f"call-{turn_index}",
            turn_index=turn_index,
            user_id=user.id,
        )
    )
    return tool


def _deliver(
    tool: RunPythonTool,
    conversation: Conversation,
    filename: str,
    content: bytes,
    **extra,
) -> dict:
    workdir = session_workdir(conversation.id)
    (workdir / "outputs" / filename).write_bytes(content)
    tool_input = {"action": "deliver_file", "path": f"outputs/{filename}", **extra}
    return asyncio.run(tool.execute(tool_input))


def _attachments(
    db_session: Session, conversation: Conversation
) -> list[AgentProjectAsset]:
    return list(
        db_session.exec(
            select(AgentProjectAsset).where(
                AgentProjectAsset.conversation_id == conversation.id
            )
        ).all()
    )


class TestReviseInPlace:
    def test_redelivery_revises_asset_in_place(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        first = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "Case_Status_Memorandum.txt",
            b"first draft",
        )
        assert first["asset"]["version"] == 1

        # A later turn re-delivers the same filename via a fresh tool
        # instance, exactly as a new chat request would.
        second = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "Case_Status_Memorandum.txt",
            b"second draft with corrections",
        )

        assert second["asset"]["asset_id"] == first["asset"]["asset_id"]
        assert second["asset"]["version"] == 2
        assert second["asset"]["size_bytes"] == len(b"second draft with corrections")
        assert "Revised" in second["message"]
        file_asset = db_session.get(FileAsset, uuid.UUID(second["asset"]["asset_id"]))
        assert file_asset is not None
        assert get_object_storage().get(file_asset.blob_key) == (
            b"second draft with corrections"
        )
        assert file_asset.extra_metadata["version"] == 2
        assert file_asset.content_hash == sha256(b"second draft with corrections").hexdigest()

    def test_revision_preserves_prior_version_and_blob(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        first = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "report.txt",
            b"v1 body",
        )
        _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "report.txt",
            b"v2 body",
        )

        asset_id = uuid.UUID(first["asset"]["asset_id"])
        versions = list_versions(db_session, AssetKind.FILE, asset_id)
        assert [v.version_number for v in versions] == [1]
        snapshot = versions[0].snapshot
        assert snapshot["version"] == 1
        assert snapshot["size_bytes"] == len(b"v1 body")
        assert snapshot["content_hash"] == sha256(b"v1 body").hexdigest()
        file_asset = db_session.get(FileAsset, asset_id)
        assert file_asset is not None
        assert snapshot["blob_key"] != file_asset.blob_key
        # The old blob is never deleted or overwritten.
        assert get_object_storage().get(snapshot["blob_key"]) == b"v1 body"

    def test_revision_updates_attachment_instead_of_adding_one(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "report.txt",
            b"v1 body",
        )
        revised = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "report.txt",
            b"v2 body",
            summary="Updated with operator corrections",
        )

        (attached,) = _attachments(db_session, conversation)
        assert str(attached.id) == revised["asset"]["conversation_asset_id"]
        assert attached.summary == "Updated with operator corrections"
        assert attached.metadata_json["version"] == 2
        assert attached.metadata_json["size_bytes"] == len(b"v2 body")
        assert attached.metadata_json["agent_generated"] is True

    def test_revision_records_edited_from_lineage_edge(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "report.txt",
            b"v1 body",
        )
        revised = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "report.txt",
            b"v2 body",
        )

        assert revised["_provenance"]["emitted"] is True
        (edge,) = db_session.exec(
            select(AssetEdge)
            .where(col(AssetEdge.downstream_id) == uuid.UUID(revised["asset"]["asset_id"]))
            .where(col(AssetEdge.edge_type) == "edited_from")
        ).all()
        assert edge.upstream_id == conversation.id
        assert edge.conversation_id == conversation.id
        assert edge.emitter_kind == "agent"
        assert edge.locator == {"turn_index": 2}
        assert edge.downstream_locator == {
            "surface": "original_blob",
            "filename": "report.txt",
        }
        assert edge.edge_metadata["version"] == 2
        assert edge.edge_metadata["revision"] is True


class TestNewAssetPaths:
    def test_deliver_as_new_forces_separate_asset(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        first = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "report.txt",
            b"v1 body",
        )
        second = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "report.txt",
            b"separate artifact",
            deliver_as_new=True,
        )

        assert second["asset"]["asset_id"] != first["asset"]["asset_id"]
        assert second["asset"]["version"] == 1
        assert len(_attachments(db_session, conversation)) == 2
        original = db_session.get(FileAsset, uuid.UUID(first["asset"]["asset_id"]))
        assert original is not None
        assert get_object_storage().get(original.blob_key) == b"v1 body"

    def test_different_filename_creates_new_asset(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        first = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "report.txt",
            b"v1 body",
        )
        second = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "appendix.txt",
            b"appendix body",
        )

        assert second["asset"]["asset_id"] != first["asset"]["asset_id"]
        assert second["asset"]["version"] == 1
        assert len(_attachments(db_session, conversation)) == 2

    def test_same_filename_in_other_conversation_is_isolated(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation_a = _conversation(db_session, project, admin_user)
        conversation_b = _conversation(db_session, project, admin_user)
        first = _deliver(
            _tool(db_session, project, admin_user, conversation_a),
            conversation_a,
            "report.txt",
            b"conversation A body",
        )

        second = _deliver(
            _tool(db_session, project, admin_user, conversation_b),
            conversation_b,
            "report.txt",
            b"conversation B body",
        )

        assert second["asset"]["asset_id"] != first["asset"]["asset_id"]
        assert second["asset"]["version"] == 1
        asset_a = db_session.get(FileAsset, uuid.UUID(first["asset"]["asset_id"]))
        assert asset_a is not None
        assert asset_a.extra_metadata["version"] == 1
        assert get_object_storage().get(asset_a.blob_key) == b"conversation A body"

    def test_non_agent_generated_attachment_is_not_revised(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        uploaded = create_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=admin_user.id,
            data=b"operator upload",
            filename="report.txt",
            content_type="text/plain",
            metadata={"source": "chat_upload"},
        )
        db_session.add(
            AgentProjectAsset(
                tenant_id=project.tenant_id,
                project_id=project.id,
                conversation_id=conversation.id,
                asset_kind=AssetKind.FILE.value,
                asset_id=uploaded.id,
                display_name="report",
                summary="Operator upload",
                metadata_json={"source": "chat_upload"},
                created_by=admin_user.id,
            )
        )
        db_session.flush()

        delivered = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "report.txt",
            b"agent artifact",
        )

        assert delivered["asset"]["asset_id"] != str(uploaded.id)
        untouched = db_session.get(FileAsset, uploaded.id)
        assert untouched is not None
        assert get_object_storage().get(untouched.blob_key) == b"operator upload"


class TestNearVariantGuard:
    def test_variant_filename_is_bounced_with_revise_nudge(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "case_status_memorandum.txt",
            b"original memo body",
        )

        result = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "case_status_memorandum_extended.txt",
            b"expanded memo body",
        )

        assert "looks like a variant" in result["error"]
        assert "case_status_memorandum.txt" in result["error"]
        assert "deliver_as_new" in result["error"]
        assert len(_attachments(db_session, conversation)) == 1

    def test_deliver_as_new_override_warns_once_then_passes(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        first = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "case_status_memorandum.txt",
            b"original memo body",
        )

        warned = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "case_status_memorandum_extended.txt",
            b"separate artifact body",
            deliver_as_new=True,
        )
        assert "still looks like a variant" in warned["error"]
        assert "retry this exact call" in warned["error"]
        assert len(_attachments(db_session, conversation)) == 1

        confirmed = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=3),
            conversation,
            "case_status_memorandum_extended.txt",
            b"separate artifact body",
            deliver_as_new=True,
        )
        assert confirmed["asset"]["asset_id"] != first["asset"]["asset_id"]
        assert len(_attachments(db_session, conversation)) == 2

    def test_short_stems_are_not_flagged(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        first = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "report.txt",
            b"report body",
        )

        second = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "report_v2.txt",
            b"second report body",
        )

        assert "error" not in second
        assert second["asset"]["asset_id"] != first["asset"]["asset_id"]

    def test_different_extension_is_not_flagged(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "case_status_memorandum.txt",
            b"memo body",
        )

        result = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "case_status_memorandum_extended.csv",
            b"col_a,col_b",
        )

        assert "error" not in result


    def test_deliver_as_new_exact_filename_skips_variant_guard(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "case_status_memorandum.txt",
            b"original memo body",
        )

        result = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "case_status_memorandum.txt",
            b"separate artifact body",
            deliver_as_new=True,
        )

        assert "error" not in result
        assert len(_attachments(db_session, conversation)) == 2

    def test_provenance_record_is_outside_sandbox_writable_root(self) -> None:
        """Sandboxed code gets workdir.parent read-write; the provenance
        record (verify gate + variant-override state) must not be in it."""
        workdir = session_workdir(uuid.uuid4())
        record = data_provenance_path(workdir).resolve()
        writable_root = workdir.parent.resolve()
        assert not record.is_relative_to(writable_root)


class TestVerifiedPageCount:
    def test_deliver_reports_verified_page_count(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        content = b"memo body"
        record_document_verified(
            session_workdir(conversation.id),
            path="outputs/memo.txt",
            rendered_pages=20,
            sha256=sha256(content).hexdigest(),
        )

        result = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "memo.txt",
            content,
        )

        assert result["asset"]["rendered_pages"] == 20
        assert "20 pages" in result["message"]

    def test_unverified_delivery_omits_page_count(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)

        result = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "notes.txt",
            b"plain notes",
        )

        assert "rendered_pages" not in result["asset"]
        assert "page" not in result["message"]


class TestPaddingGate:
    @staticmethod
    def _docx(paragraphs: list[str]) -> bytes:
        from io import BytesIO

        import docx

        document = docx.Document()
        for text in paragraphs:
            document.add_paragraph(text)
        buffer = BytesIO()
        document.save(buffer)
        return buffer.getvalue()

    def test_padded_docx_is_refused_even_when_verified(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        filler = (
            "Extended procedural, evidentiary, and legal analysis regarding "
            "the matter continues to involve complex coordination."
        )
        content = self._docx(["Real intro paragraph with substance."] + [filler] * 10)
        record_document_verified(
            session_workdir(conversation.id),
            path="outputs/memo.docx",
            rendered_pages=11,
            sha256=sha256(content).hexdigest(),
        )

        result = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "memo.docx",
            content,
        )

        assert "padding" in result["error"]
        assert "duplicated paragraph" in result["error"]
        assert len(_attachments(db_session, conversation)) == 0

    def test_varied_docx_delivers_normally(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        content = self._docx(
            [
                f"Substantive paragraph number {n} discussing a distinct "
                "aspect of the litigation record in detail."
                for n in range(12)
            ]
        )
        record_document_verified(
            session_workdir(conversation.id),
            path="outputs/memo.docx",
            rendered_pages=2,
            sha256=sha256(content).hexdigest(),
        )

        result = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "memo.docx",
            content,
        )

        assert "error" not in result
        assert result["asset"]["rendered_pages"] == 2


class TestSchema:
    def test_schema_declares_deliver_as_new(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        properties = tool.schema()["parameters"]["properties"]
        assert properties["deliver_as_new"]["type"] == "boolean"
        assert "revises" in tool.schema()["description"]
