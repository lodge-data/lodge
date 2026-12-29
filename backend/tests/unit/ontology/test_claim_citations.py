from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pyarrow as pa
import pytest
from sqlmodel import Session, select

from backend.core.agent import project_sql_evidence
from backend.core.agent._claim_citations import (
    build_claim_citation_payload,
    record_claim_citations,
)
from backend.core.agent.document_search_tools import GetChunkContextTool, SearchDocumentsTool
from backend.core.agent.document_workspace.search_tools import SearchDocumentWorkspacesTool
from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.communications.conversations import Conversation, Message
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_locators import LocatorValidationError, validate_asset_locator
from backend.modules.assets import AssetKind

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def test_conversation_locator_accepts_claim_offsets() -> None:
    locator = validate_asset_locator(
        AssetKind.CONVERSATION,
        {
            "message_id": "msg-1",
            "claim_id": "claim-1",
            "start_offset": 3,
            "end_offset": 14,
        },
    )

    assert locator == {
        "message_id": "msg-1",
        "claim_id": "claim-1",
        "start_offset": 3,
        "end_offset": 14,
    }


def test_conversation_locator_rejects_inverted_offsets() -> None:
    with pytest.raises(LocatorValidationError):
        validate_asset_locator(
            AssetKind.CONVERSATION,
            {"claim_id": "claim-1", "start_offset": 10, "end_offset": 4},
        )


def test_conversation_locator_rejects_partial_offsets() -> None:
    with pytest.raises(LocatorValidationError):
        validate_asset_locator(
            AssetKind.CONVERSATION,
            {"claim_id": "claim-1", "start_offset": 10},
        )


def test_build_claim_citation_payload_requires_sources() -> None:
    with pytest.raises(ValueError):
        build_claim_citation_payload(
            "The notes app feedback asks for reliable offline sync across devices.",
            [],
        )


def test_search_documents_emits_source_refs(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.core.db.session as db_session_module

    # Only hits on documents the agent may read are returned.
    document = Document(
        title="thread.txt",
        source_path="gmail/thread.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
    )
    db_session.add(document)
    db_session.commit()
    document_id = str(document.id)
    connection = db_session.get_bind()
    monkeypatch.setattr(
        db_session_module,
        "_session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )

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
                        "filename": "thread.txt",
                        "chunk_index": 4,
                    },
                    score=0.92,
                    content="People complain that notes apps lose sync state.",
                )
            ]

    tool = SearchDocumentsTool(_Embedder(), _Vectors(), project.id, project.tenant_id)
    result = asyncio.run(tool.execute({"query": "notes sync"}))

    ref = result["results"][0]["source_refs"][0]
    assert ref == {
        "kind": "document",
        "id": document_id,
        "locator": {"chunk_index": 4},
        "label": "thread.txt",
        "edge_type": "quotes_from",
    }


def test_search_documents_resolves_promoted_filename_to_title(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Promoted deliverables carry ``file-promotion:<id>`` source paths in
    vector metadata; results must label them with the document title."""
    import backend.core.db.session as db_session_module

    document = Document(
        title="Ridgeline Motors Case Status Memorandum",
        source_path="file-promotion:cccccccc-0000-4000-8000-000000000018.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        project_id=project.id,
        processing_status="complete",
    )
    db_session.add(document)
    db_session.commit()

    connection = db_session.get_bind()
    monkeypatch.setattr(
        db_session_module,
        "_session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )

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
                        "document_id": str(document.id),
                        "filename": document.source_path,
                        "chunk_index": 1,
                    },
                    score=0.9,
                    content="The consent decree requires buyback offers.",
                )
            ]

    tool = SearchDocumentsTool(_Embedder(), _Vectors(), project.id, project.tenant_id)
    result = asyncio.run(tool.execute({"query": "consent decree"}))

    row = result["results"][0]
    assert row["filename"] == "Ridgeline Motors Case Status Memorandum"
    assert row["source_refs"][0]["label"] == "Ridgeline Motors Case Status Memorandum"


def test_search_documents_never_resolves_titles_across_projects(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Document ids in vector metadata are untrusted; nothing about a foreign
    project's document is returned, even if its id appears there."""
    import backend.core.db.session as db_session_module

    other_project = Project(name="Other tenant project", owner_id=admin_user.id)
    db_session.add(other_project)
    db_session.flush()
    foreign = Document(
        title="Foreign Confidential Memo",
        source_path="file-promotion:00000000-0000-4000-8000-000000000000.docx",
        mime_type="text/plain",
        project_id=other_project.id,
        processing_status="complete",
    )
    db_session.add(foreign)
    db_session.commit()

    connection = db_session.get_bind()
    monkeypatch.setattr(
        db_session_module,
        "_session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )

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
                        "document_id": str(foreign.id),
                        "filename": foreign.source_path,
                        "chunk_index": 0,
                    },
                    score=0.8,
                    content="poisoned metadata pointing at a foreign document",
                )
            ]

    tool = SearchDocumentsTool(_Embedder(), _Vectors(), project.id, project.tenant_id)
    result = asyncio.run(tool.execute({"query": "memo"}))

    assert result["results"] == []
    assert "Foreign Confidential Memo" not in str(result)


def test_search_document_workspaces_emits_source_refs(project: Project) -> None:
    workspace_id = "22222222-2222-4222-8222-222222222222"

    class _Embedder:
        def dimension(self) -> int:
            return 3

        async def embed_query(self, _query: str) -> list[float]:
            return [0.1, 0.2, 0.3]

    class _Vectors:
        def __init__(self) -> None:
            self.collection_name = None

        def collection(self, name: str, _dimension: int):
            self.collection_name = name
            return self

        async def ensure_collection(self, *_args, **_kwargs) -> None:
            return None

        async def search(self, *_args, **_kwargs) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(
                    metadata={
                        "workspace_id": workspace_id,
                        "name": "Draft memo",
                        "chunk_index": 2,
                    },
                    score=0.89,
                    content="The draft memo discusses offline sync.",
                )
            ]

    vectors = _Vectors()
    tool = SearchDocumentWorkspacesTool(_Embedder(), vectors, project.id)
    result = asyncio.run(tool.execute({"query": "offline sync"}))

    assert vectors.collection_name == "document_workspace_embeddings"
    ref = result["results"][0]["source_refs"][0]
    assert ref == {
        "kind": "document_workspace",
        "id": workspace_id,
        "locator": {"chunk_index": 2},
        "label": "Draft memo",
        "edge_type": "quotes_from",
    }


def test_get_chunk_context_emits_source_refs(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        title="Notes feedback",
        source_path="gmail/thread.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
    )
    db_session.add(document)
    db_session.commit()
    db_session.refresh(document)
    db_session.add(
        DocumentChunk(
            document_id=document.id,
            chunk_index=0,
            content="People want reliable sync.",
            token_count=5,
        )
    )
    db_session.commit()

    tool = GetChunkContextTool(session_factory, project.id)
    result = tool._execute_sync(
        {
            "document_id": str(document.id),
            "chunk_index": 0,
            "window": 0,
        }
    )

    assert result["source_refs"] == [
        {
            "kind": "document",
            "id": str(document.id),
            "locator": {"chunk_index": 0},
            "label": "Notes feedback chunk 0",
            "edge_type": "quotes_from",
        }
    ]


def test_query_project_sql_emits_source_refs(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = DataTable(
        project_id=project.id,
        display_name="Notes survey",
        pg_table_name="data_abcd1234_notes",
        columns=[{"name": "theme", "type": "TEXT"}],
        row_count=1,
        source_filename="notes.csv",
        status="active",
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)

    def _fake_query_agent_tables(*_args, **_kwargs):
        return pa.table({"theme": ["sync"]})

    monkeypatch.setattr(project_sql_evidence, "query_agent_tables", _fake_query_agent_tables)

    tool = QueryProjectSqlTool(
        session_factory,
        project.id,
        [QueryProjectSqlTool._table_meta(table)],
        user_id=project.owner_id,
    )
    result = tool._execute_sync({"action": "sql", "sql": 'SELECT theme FROM "Notes survey"'})

    assert result["source_refs"] == [
        {
            "kind": "datatable",
            "id": str(table.id),
            "locator": None,
            "label": "Notes survey",
            "edge_type": "cites",
        }
    ]


@pytest.mark.parametrize(
    ("given", "saved"),
    # The second is how a delivered file or app labels itself: lineage, not a citation.
    [("quotes_from", "quotes_from"), ("generated_from", "cites")],
)
def test_record_claim_citations_targets_conversation(
    given: str,
    saved: str,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    document = Document(
        title="F5Bot note feedback",
        source_path="gmail/thread.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
    )
    conversation = Conversation(project_id=project.id, user_id=admin_user.id)
    db_session.add(document)
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(document)
    db_session.refresh(conversation)
    message = Message(
        conversation_id=conversation.id,
        role="assistant",
        content="People want notes to sync reliably.",
    )
    db_session.add(message)
    db_session.commit()
    db_session.refresh(message)

    payload = build_claim_citation_payload(
        message.content,
        [
            {
                "kind": "document",
                "id": str(document.id),
                "locator": {"paragraph_id": 1},
                "label": document.title,
                "edge_type": given,
            }
        ],
    )

    recorded = record_claim_citations(
        db_session,
        conversation_id=conversation.id,
        message_id=message.id,
        text=message.content,
        payload=payload,
        user_id=admin_user.id,
        model_id="test-model",
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert recorded[0]["sources"][0]["edge_type"] == saved
    edge = db_session.exec(
        select(AssetEdge).where(AssetEdge.conversation_id == conversation.id)
    ).one()
    assert edge.upstream_kind == "document"
    assert edge.downstream_kind == "conversation"
    assert edge.downstream_id == conversation.id
    assert edge.emitter_kind == "agent"
    assert edge.model_id == "test-model"
    assert edge.conversation_id == conversation.id
    assert edge.created_by == admin_user.id
    assert edge.downstream_locator is not None
    assert edge.downstream_locator["message_id"] == str(message.id)
    assert edge.downstream_locator["claim_id"] == "claim-1"


def test_record_claim_citations_preserves_same_asset_locator_edges(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    document = Document(
        title="F5Bot note feedback",
        source_path="gmail/thread.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
    )
    conversation = Conversation(project_id=project.id, user_id=admin_user.id)
    db_session.add(document)
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(document)
    db_session.refresh(conversation)
    message = Message(
        conversation_id=conversation.id,
        role="assistant",
        content="People want notes to sync reliably.",
    )
    db_session.add(message)
    db_session.commit()
    db_session.refresh(message)

    payload = build_claim_citation_payload(
        message.content,
        [
            {
                "kind": "document",
                "id": str(document.id),
                "locator": {"chunk_index": 1},
                "label": "chunk 1",
                "edge_type": "quotes_from",
            },
            {
                "kind": "document",
                "id": str(document.id),
                "locator": {"chunk_index": 2},
                "label": "chunk 2",
                "edge_type": "quotes_from",
            },
        ],
    )

    recorded = record_claim_citations(
        db_session,
        conversation_id=conversation.id,
        message_id=message.id,
        text=message.content,
        payload=payload,
        user_id=admin_user.id,
        model_id="test-model",
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    sources = recorded[0]["sources"]
    assert [source["locator"] for source in sources] == [
        {"chunk_index": 1},
        {"chunk_index": 2},
    ]
    assert sources[0]["edge_id"] != sources[1]["edge_id"]
