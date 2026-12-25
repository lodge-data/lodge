"""A deterministic operation agent exercising real document read and report tools."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

from sqlmodel import Session

from backend.core.agent.document_search_tools import GetChunkContextTool, SearchDocumentsTool
from backend.core.llm.dispatch import EmbeddingModelMissingError
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.vectors.base import VectorSearchResult
from backend.models.documents.documents import Document
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import agent_task_runtime as runtime_module
from backend.modules.ontology.operations.agent_result import record_agent_operation_result


class _Embedder:
    async def embed_query(self, query: str) -> list[float]:
        return [0.0]

    def dimension(self) -> int:
        return 1


class _Vectors:
    def __init__(self, document: Document) -> None:
        self._document = document

    async def ensure_collection(self, name: str, dimension: int) -> None:
        return None

    async def search(self, **_kwargs: Any) -> list[VectorSearchResult]:
        return [
            VectorSearchResult(
                id=str(uuid.uuid4()),
                score=0.8,
                content="The vendor is Harbor Hardware.",
                metadata={"document_id": str(self._document.id), "chunk_index": 0},
            )
        ]


def _install_reading_agent(
    monkeypatch,
    db_session: Session,
    project: Project,
    doc_a: Document,
    doc_b: Document,
    doc_c: Document,
) -> dict[str, Any]:
    """A stand-in model that reads through the real document tools, then reports."""

    seen: dict[str, Any] = {}

    def session_factory() -> Session:
        return Session(db_session.get_bind())

    monkeypatch.setattr("backend.core.db.session.get_session", session_factory)

    class FakeAgentLoop:
        def __init__(self, **kwargs: Any) -> None:
            seen["calls"] = seen.get("calls", 0) + 1
            seen["conversation_id"] = kwargs["conversation_id"]
            seen["principal"] = get_access_principal()
            seen["tenant"] = get_tenant_id()
            self.delivered_artifacts: list = []
            self.consulted_source_refs: list = []
            self.final_claim_citations: list = []
            self.consulted_refs_truncated = False
            self.unfunded_input_tokens = 0
            self.unfunded_output_tokens = 0
            self.unfunded_cached_input_tokens = 0

    def fake_run_agent_loop(agent, messages, **_kwargs):
        conversation_id = seen["conversation_id"]
        chunk_tool = GetChunkContextTool(session_factory, project.id, conversation_id)
        search_tool = SearchDocumentsTool(
            _Embedder(),  # type: ignore[arg-type]
            _Vectors(doc_c),  # type: ignore[arg-type]
            project.id,
            tenant_id=project.tenant_id,
            conversation_id=conversation_id,
        )

        async def read() -> None:
            # The same chunk twice: one read, one edge.
            for _ in range(2):
                await chunk_tool.execute(
                    {"document_id": str(doc_a.id), "chunk_index": 1, "window": 0}
                )
            # Shown by search but never opened: coverage only, no lineage.
            search = await search_tool.execute({"query": "vendor"})
            assert [row["document_id"] for row in search["results"]] == [str(doc_c.id)]
            # Opened after searching: a located read.
            await chunk_tool.execute({"document_id": str(doc_b.id), "chunk_index": 2, "window": 0})

        asyncio.run(read())
        with session_factory() as other:
            run = other.get(OntologyOperationRun, seen["run_id"])
            record_agent_operation_result(
                other,
                run=run,
                operation_type=other.get(OntologyOperationTypeDefinition, run.operation_type_id),
                values={"vendor_name": "Harbor Hardware"},
            )
            other.commit()
        return {"final_text": "Harbor Hardware.", "events": []}

    def _no_embedder(_session):
        raise EmbeddingModelMissingError()

    monkeypatch.setattr(
        runtime_module,
        "get_active_agent",
        lambda _session: SimpleNamespace(
            api_key="test-key",
            model="test-model",
            base_url=None,
            provider="chatgpt_codex",
            client_type="chatgpt_codex",
            supports_reasoning=False,
            output_token_ceiling=4096,
            context_window=272_000,
            supports_vision=False,
        ),
    )
    monkeypatch.setattr(runtime_module, "get_active_embedder", _no_embedder)
    monkeypatch.setattr(
        "backend.core.agent.context.build_agent_context", lambda *args, **kwargs: ([], [])
    )
    monkeypatch.setattr(runtime_module, "build_system_prompt", lambda *a, **k: "system prompt")
    monkeypatch.setattr(runtime_module, "AgentLoop", FakeAgentLoop)
    monkeypatch.setattr(
        runtime_module,
        "continue_active_goal",
        lambda session, session_factory, agent, result, project, conversation, sink: (result, 0),
    )
    monkeypatch.setattr(runtime_module, "_run_agent_loop", fake_run_agent_loop)
    return seen
