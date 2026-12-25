"""Research-coverage ledger, deliverable plans, and deliver gates.

Pins the contract behind the sectioned-drafting loop: content-returning
retrieval tools write the conversation's read ledger; plan_deliverable
registers an outline whose declared sources must be read before
delivery; a documents-rich project refuses (warn-once) a .docx delivered
with zero research; every delivery reports its coverage numbers.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.document_search_tools import SearchDocumentsTool
from backend.core.agent.run_python.provenance_records import (
    load_documents_read,
    record_document_verified,
    record_documents_read,
    record_stage_query_outcome,
)
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.run_python.tool import RunPythonTool
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def _conversation(db_session: Session, project: Project, user: User) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="Coverage test",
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


def _seed_documents(db_session: Session, project: Project, count: int) -> list[Document]:
    documents = []
    for n in range(count):
        document = Document(
            title=f"Docket entry {n}",
            source_path=f"seed/{n}.txt",
            mime_type="text/plain",
            project_id=project.id,
            processing_status="complete",
        )
        db_session.add(document)
        documents.append(document)
    db_session.flush()
    return documents


def _docx(paragraphs: list[str]) -> bytes:
    import docx

    document = docx.Document()
    for text in paragraphs:
        document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _verified_docx(conversation: Conversation, filename: str) -> bytes:
    content = _docx(
        [f"Substantive paragraph {n} covering a distinct aspect of the record." for n in range(8)]
    )
    record_document_verified(
        session_workdir(conversation.id),
        path=f"outputs/{filename}",
        rendered_pages=2,
        sha256=sha256(content).hexdigest(),
    )
    return content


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


class TestReadLedger:
    def test_record_documents_read_dedupes(self) -> None:
        conversation_id = uuid.uuid4()
        record_documents_read(conversation_id, ["a", "b"])
        record_documents_read(conversation_id, ["b", "c", ""])

        assert load_documents_read(conversation_id) == {"a", "b", "c"}

    def test_search_documents_records_reads(
        self, db_session: Session, session_factory, project: Project, monkeypatch
    ) -> None:
        # Only documents the agent can open are returned, and so recorded.
        monkeypatch.setattr("backend.core.db.session.get_session", session_factory)
        conversation_id = uuid.uuid4()
        document_id = str(_seed_documents(db_session, project, 1)[0].id)

        class _Embedder:
            def dimension(self) -> int:
                return 3

            async def embed_query(self, _query: str) -> list[float]:
                return [0.1, 0.2, 0.3]

        class _Vectors:
            async def ensure_collection(self, *_args, **_kwargs) -> None:
                return None

            async def search(self, *_args, **_kwargs) -> list[SimpleNamespace]:
                return [
                    SimpleNamespace(
                        metadata={
                            "document_id": document_id,
                            "filename": "entry.txt",
                            "chunk_index": 0,
                        },
                        score=0.9,
                        content="chunk content",
                    )
                ]

        tool = SearchDocumentsTool(
            _Embedder(),
            _Vectors(),
            project.id,
            tenant_id=project.tenant_id,
            conversation_id=conversation_id,
        )
        asyncio.run(tool.execute({"query": "anything"}))

        assert document_id in load_documents_read(conversation_id)


class TestPlanDeliverable:
    def test_plan_requires_valid_project_documents(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = asyncio.run(
            tool.execute(
                {
                    "action": "plan_deliverable",
                    "path": "outputs/memo.docx",
                    "sections": [{"title": "Overview", "source_document_ids": [str(uuid.uuid4())]}],
                }
            )
        )

        assert "do not exist in this project" in result["error"]

    def test_plan_rejects_empty_sources_and_bad_ids(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        no_sources = asyncio.run(
            tool.execute(
                {
                    "action": "plan_deliverable",
                    "path": "outputs/memo.docx",
                    "sections": [{"title": "Overview"}],
                }
            )
        )
        assert "declares no source documents" in no_sources["error"]

        bad_id = asyncio.run(
            tool.execute(
                {
                    "action": "plan_deliverable",
                    "path": "outputs/memo.docx",
                    "sections": [{"title": "Overview", "source_document_ids": ["not-a-uuid"]}],
                }
            )
        )
        assert "invalid document id" in bad_id["error"]

    def test_registered_plan_blocks_delivery_until_sources_read(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        documents = _seed_documents(db_session, project, 2)
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        plan = asyncio.run(
            tool.execute(
                {
                    "action": "plan_deliverable",
                    "path": "outputs/memo.docx",
                    "target_pages": 20,
                    "sections": [
                        {
                            "title": "Overview",
                            "source_document_ids": [str(documents[0].id)],
                        },
                        {
                            "title": "History",
                            "source_document_ids": [str(documents[1].id)],
                        },
                    ],
                }
            )
        )
        assert plan["ok"] is True
        assert plan["distinct_source_documents"] == 2
        assert "thin for a 20-page target" in plan["warning"]

        content = _verified_docx(conversation, "memo.docx")
        blocked = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "memo.docx",
            content,
        )
        assert "you have not read yet" in blocked["error"]
        assert "Docket entry 0" in blocked["error"]

        record_documents_read(conversation.id, [str(d.id) for d in documents])
        shortfall = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=3),
            conversation,
            "memo.docx",
            content,
        )
        assert "targets 20 pages" in shortfall["error"]
        assert "verified render is 2 pages" in shortfall["error"]
        assert "section by section" in shortfall["error"]

        delivered = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=4),
            conversation,
            "memo.docx",
            content,
        )
        assert "error" not in delivered
        assert delivered["research_coverage"]["documents_read"] == 2
        assert delivered["research_coverage"]["documents_total"] == 2
        assert "Research coverage" in delivered["message"]

    def test_plan_for_one_filename_does_not_gate_another(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        documents = _seed_documents(db_session, project, 2)
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        asyncio.run(
            tool.execute(
                {
                    "action": "plan_deliverable",
                    "path": "outputs/memo.docx",
                    "sections": [
                        {
                            "title": "Overview",
                            "source_document_ids": [str(documents[0].id)],
                        }
                    ],
                }
            )
        )

        content = _verified_docx(conversation, "report.docx")
        delivered = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "report.docx",
            content,
        )

        assert "error" not in delivered

    def test_plan_without_target_or_with_met_target_delivers_clean(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        documents = _seed_documents(db_session, project, 1)
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        asyncio.run(
            tool.execute(
                {
                    "action": "plan_deliverable",
                    "path": "outputs/memo.docx",
                    "target_pages": 3,
                    "sections": [
                        {
                            "title": "Overview",
                            "source_document_ids": [str(documents[0].id)],
                        }
                    ],
                }
            )
        )
        record_documents_read(conversation.id, [str(documents[0].id)])

        # _verified_docx records a 2-page render; 2 >= 3 * 0.5 meets the
        # shortfall fraction, so no bounce.
        content = _verified_docx(conversation, "memo.docx")
        delivered = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "memo.docx",
            content,
        )

        assert "error" not in delivered

    def test_replan_rearms_the_shortfall_warning(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        documents = _seed_documents(db_session, project, 1)
        conversation = _conversation(db_session, project, admin_user)
        plan_input = {
            "action": "plan_deliverable",
            "path": "outputs/memo.docx",
            "target_pages": 20,
            "sections": [
                {
                    "title": "Overview",
                    "source_document_ids": [str(documents[0].id)],
                }
            ],
        }
        asyncio.run(_tool(db_session, project, admin_user, conversation).execute(plan_input))
        record_documents_read(conversation.id, [str(documents[0].id)])
        content = _verified_docx(conversation, "memo.docx")

        first = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "memo.docx",
            content,
        )
        assert "targets 20 pages" in first["error"]

        # Re-registering the (unchanged) plan must re-arm the warning —
        # a consumed token cannot let a fresh plan deliver short silently.
        asyncio.run(
            _tool(db_session, project, admin_user, conversation, turn_index=3).execute(plan_input)
        )
        again = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=4),
            conversation,
            "memo.docx",
            content,
        )
        assert "targets 20 pages" in again["error"]


class TestZeroResearchGate:
    def test_docx_with_zero_reads_bounces_once_then_passes(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        _seed_documents(db_session, project, 12)
        conversation = _conversation(db_session, project, admin_user)
        content = _verified_docx(conversation, "memo.docx")

        blocked = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "memo.docx",
            content,
        )
        assert "without having retrieved content" in blocked["error"]
        assert "retry this exact call" in blocked["error"]

        delivered = _deliver(
            _tool(db_session, project, admin_user, conversation, turn_index=2),
            conversation,
            "memo.docx",
            content,
        )
        assert "error" not in delivered
        assert delivered["research_coverage"]["documents_read"] == 0

    def test_reads_or_table_exports_satisfy_the_gate(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        documents = _seed_documents(db_session, project, 12)
        conversation = _conversation(db_session, project, admin_user)
        record_documents_read(conversation.id, [str(documents[0].id)])
        content = _verified_docx(conversation, "memo.docx")

        delivered = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "memo.docx",
            content,
        )
        assert "error" not in delivered

        table_conversation = _conversation(db_session, project, admin_user)
        record_stage_query_outcome(
            session_workdir(table_conversation.id),
            ok=True,
            export={"staged_path": "inputs/rows.csv", "row_count": 5},
        )
        table_content = _verified_docx(table_conversation, "tables.docx")
        table_delivered = _deliver(
            _tool(db_session, project, admin_user, table_conversation),
            table_conversation,
            "tables.docx",
            table_content,
        )
        assert "error" not in table_delivered

    def test_non_docx_deliveries_skip_the_gate(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Small-corpus exemption is pinned by TestPaddingGate, whose
        # project holds fewer documents than the gate minimum and delivers
        # .docx files with zero reads.
        _seed_documents(db_session, project, 12)
        conversation = _conversation(db_session, project, admin_user)

        text_delivery = _deliver(
            _tool(db_session, project, admin_user, conversation),
            conversation,
            "notes.txt",
            b"plain notes",
        )
        assert "error" not in text_delivery
