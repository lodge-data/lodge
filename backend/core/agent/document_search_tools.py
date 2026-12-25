"""Document search and context tools for the research agent."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Optional

from backend.core.agent._source_refs import source_ref
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec, page_envelope
from backend.core.agent.run_python.document_reads import (
    DocumentRead,
    chunk_page_fields,
)
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.vectors.base import VectorStore
from backend.core.vectors.collections import DOCUMENT_VECTOR_COLLECTION

logger = logging.getLogger(__name__)


def _document_vectors(
    vectors: VectorStore,
    embedder: EmbeddingProvider,
) -> VectorStore:
    collection = getattr(vectors, "collection", None)
    if callable(collection):
        return collection(DOCUMENT_VECTOR_COLLECTION, embedder.dimension())
    return vectors


class SearchDocumentsTool(Tool):
    """Semantic search over the project's ingested documents."""

    def __init__(
        self,
        embedder: EmbeddingProvider,
        vectors: VectorStore,
        project_id: uuid.UUID,
        tenant_id: Optional[uuid.UUID] = None,
        conversation_id: Optional[uuid.UUID] = None,
    ):
        self._embedder = embedder
        self._vectors = _document_vectors(vectors, embedder)
        self._project_id = project_id
        self._tenant_id = tenant_id
        self._conversation_id = conversation_id
        self._collection_ready = False

    def name(self) -> str:
        return "search_documents"

    def requires_source_refs(self) -> bool:
        return True

    def schema(self) -> dict:
        return {
            "name": "search_documents",
            "description": (
                "Search the project's document collection using semantic similarity. "
                "Returns the most relevant text chunks with source information, "
                "including page_number (the page the chunk starts on) and page_numbers "
                "(every page it covers) when the document has pages. "
                "Use this to find evidence, facts, or context from ingested documents; "
                "open a hit with get_chunk_context before citing it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query optimized for semantic similarity",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Number of results to return (default 10, max 20)",
                    },
                },
                "required": ["query"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        if not self._collection_ready:
            await self._vectors.ensure_collection(
                DOCUMENT_VECTOR_COLLECTION,
                self._embedder.dimension(),
            )
            self._collection_ready = True
        query = tool_input["query"]
        top_k = min(tool_input.get("top_k", 10), 20)
        embedding = await self._embedder.embed_query(query)
        results = await self._vectors.search(
            query_vector=embedding,
            top_k=top_k,
            filter_metadata={"project_id": str(self._project_id)},
            tenant_id=self._tenant_id,
        )
        # Embedding metadata stores ``filename`` from ingestion, which for
        # promoted files is the internal ``file-promotion:<id>`` source
        # path — resolve display labels from the documents' real titles.
        titles = await asyncio.to_thread(
            self._document_titles,
            [r.metadata.get("document_id") for r in results],
        )
        # Only chunks of documents the agent may use are returned.
        results = [r for r in results if str(r.metadata.get("document_id")) in titles]
        # These results carry chunk content — count them as reads in the
        # conversation's research-coverage ledger.
        await asyncio.to_thread(
            _record_reads,
            self._conversation_id,
            # Shown, not opened: counts toward research coverage but links
            # no lineage. A hit the agent opens goes through get_chunk_context.
            [r.metadata.get("document_id") for r in results],
        )
        return {
            "results": [
                {
                    "document_id": r.metadata.get("document_id", ""),
                    "filename": titles[str(r.metadata.get("document_id"))]
                    or r.metadata.get("filename", ""),
                    "chunk_index": r.metadata.get("chunk_index", 0),
                    **chunk_page_fields(r.metadata),
                    "score": round(r.score, 3),
                    "content": r.content,
                    "source_refs": (
                        [
                            source_ref(
                                kind="document",
                                asset_id=r.metadata["document_id"],
                                locator={"chunk_index": r.metadata.get("chunk_index", 0)},
                                label=str(
                                    titles[str(r.metadata.get("document_id"))]
                                    or r.metadata.get("filename")
                                    or "Document chunk"
                                ),
                                edge_type="quotes_from",
                            )
                        ]
                        if r.metadata.get("document_id")
                        else []
                    ),
                }
                for r in results
            ]
        }

    def _document_titles(self, document_ids: list) -> dict[str, str | None]:
        """Titles of the listed documents the agent may use, keyed by id.

        A document missing from the result is unreadable, outside this project,
        or withheld from agents, and its chunks are not returned.
        """
        ids = []
        for raw in document_ids:
            try:
                ids.append(uuid.UUID(str(raw)))
            except (TypeError, ValueError):
                continue
        if not ids:
            return {}
        from sqlmodel import col, or_, select

        from backend.core.agent.agent_disclosure import agent_hidden_ids
        from backend.core.db.session import get_session
        from backend.models.documents.documents import Document
        from backend.modules.assets.types import AssetKind

        with get_session() as session:
            # Scope to this tool's project/tenant: document ids come
            # from vector metadata, which must never be trusted to
            # resolve titles across project boundaries.
            rows = session.exec(
                select(Document.id, Document.title)
                .where(col(Document.id).in_(ids))
                .where(Document.project_id == self._project_id)
                .where(
                    or_(
                        col(Document.tenant_id) == self._tenant_id,
                        col(Document.tenant_id).is_(None),
                    )
                )
            ).all()
            hidden = agent_hidden_ids(
                session, self._project_id, AssetKind.DOCUMENT, [doc_id for doc_id, _ in rows]
            )
        return {str(doc_id): title or None for doc_id, title in rows if doc_id not in hidden}

    def is_read_only(self) -> bool:
        return True


def _record_reads(
    conversation_id: Optional[uuid.UUID], reads: list[str | DocumentRead | None]
) -> None:
    """Best-effort write to the conversation's read ledger.

    The ledger is the one record of what an agent read: research coverage
    counts it, and agent-run lineage links each located read to the run.
    """
    if conversation_id is None:
        return
    from backend.core.agent.run_python.provenance_records import (
        record_documents_read,
    )

    try:
        record_documents_read(
            conversation_id,
            [read if isinstance(read, DocumentRead) else str(read) for read in reads if read],
        )
    except Exception:  # noqa: BLE001 - the ledger must never fail retrieval
        logger.warning("could not record document reads for %s", conversation_id, exc_info=True)


class GetChunkContextTool(Tool):
    """Get surrounding chunks for more context around a search result."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        conversation_id: Optional[uuid.UUID] = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._conversation_id = conversation_id

    def _execute_sync(self, tool_input: dict) -> Any:
        from sqlmodel import col, select

        from backend.core.agent.agent_disclosure import agent_hidden_ids
        from backend.models.documents.documents import Document, DocumentChunk
        from backend.modules.assets.types import AssetKind

        doc_id = tool_input["document_id"]
        chunk_idx = tool_input["chunk_index"]
        window = min(tool_input.get("window", 1), 10)

        with self._session_factory() as session:
            doc = session.get(Document, uuid.UUID(doc_id))
            if (
                doc is None
                or doc.project_id != self._project_id
                or agent_hidden_ids(session, self._project_id, AssetKind.DOCUMENT, [doc.id])
            ):
                return {"error": "Document not found"}

            chunks = session.exec(
                select(DocumentChunk)
                .where(
                    DocumentChunk.document_id == uuid.UUID(doc_id),
                    DocumentChunk.chunk_index >= chunk_idx - window,
                    DocumentChunk.chunk_index <= chunk_idx + window,
                )
                .order_by(col(DocumentChunk.chunk_index))
            ).all()
            # Read once per chunk: the ledger locates each read at its start
            # page, and the agent gets the same pages to cite.
            pages = {c.chunk_index: chunk_page_fields(c.metadata_json) for c in chunks}

            _record_reads(
                self._conversation_id,
                [
                    DocumentRead(
                        document_id=str(doc.id),
                        chunk_index=c.chunk_index,
                        page_number=pages[c.chunk_index]["page_number"],
                    )
                    for c in chunks
                ],
            )
            return {
                "document_title": doc.title,
                "document_id": str(doc.id),
                "chunks": [
                    {
                        "chunk_index": c.chunk_index,
                        **pages[c.chunk_index],
                        "content": c.content,
                        "source_refs": [
                            source_ref(
                                kind="document",
                                asset_id=doc.id,
                                locator={"chunk_index": c.chunk_index},
                                label=f"{doc.title} chunk {c.chunk_index}",
                                edge_type="quotes_from",
                            )
                        ],
                    }
                    for c in chunks
                ],
                "source_refs": [
                    source_ref(
                        kind="document",
                        asset_id=doc.id,
                        locator={"chunk_index": c.chunk_index},
                        label=f"{doc.title} chunk {c.chunk_index}",
                        edge_type="quotes_from",
                    )
                    for c in chunks
                ],
            }

    def name(self) -> str:
        return "get_chunk_context"

    def requires_source_refs(self) -> bool:
        return True

    def schema(self) -> dict:
        return {
            "name": "get_chunk_context",
            "description": (
                "Get additional context around a specific document chunk. "
                "Returns the chunk and its neighbors from the same document. Each chunk "
                "carries page_number (the page it starts on) and page_numbers (every page "
                "it covers); both are empty when the document has no pages. When you cite "
                "a passage, give the page it is on as `page` with the exact quote: if the "
                "chunk covers several pages, cite the one the quoted words are on, and "
                "never guess a page that is not listed."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {
                        "type": "string",
                        "description": "Document ID from search results",
                    },
                    "chunk_index": {
                        "type": "integer",
                        "description": "Chunk index to center on",
                    },
                    "window": {
                        "type": "integer",
                        "description": "Chunks before and after to include (default 1)",
                    },
                },
                "required": ["document_id", "chunk_index"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def is_read_only(self) -> bool:
        return True


class ListDocumentsTool(Tool):
    """List documents available in the project."""

    def __init__(self, session_factory, project_id: uuid.UUID):
        self._session_factory = session_factory
        self._project_id = project_id

    def name(self) -> str:
        return "list_documents"

    def schema(self) -> dict:
        return {
            "name": "list_documents",
            "description": (
                "List documents available in this project. "
                "Use to understand what data sources exist before searching. "
                "total is the full project corpus size; while next_offset is "
                "present, page through the rest before concluding anything "
                "about what the corpus does or does not contain."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Max documents to return (default 50, max 100)",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Skip this many documents (for paging)",
                    },
                },
            },
        }

    def _execute_sync(self, tool_input: dict) -> Any:
        from sqlmodel import col, select

        from backend.core.agent.agent_disclosure import agent_hidden_ids
        from backend.models.documents.documents import Document
        from backend.modules.assets.types import AssetKind

        limit = min(tool_input.get("limit", 50), 100)
        raw_offset = tool_input.get("offset", 0)
        offset = max(raw_offset if isinstance(raw_offset, int) else 0, 0)

        with self._session_factory() as session:
            # Every document the agent may use, in listing order: the total
            # and the page both count only those, so a withheld document
            # looks exactly like one that does not exist.
            ordered_ids = list(
                session.exec(
                    select(Document.id)
                    .where(Document.project_id == self._project_id)
                    .where(col(Document.deleted_at).is_(None))
                    .order_by(col(Document.updated_at).desc(), col(Document.id))
                ).all()
            )
            hidden = agent_hidden_ids(session, self._project_id, AssetKind.DOCUMENT, ordered_ids)
            admitted = [doc_id for doc_id in ordered_ids if doc_id not in hidden]
            total = len(admitted)
            page_ids = admitted[offset : offset + limit]
            by_id = {
                doc.id: doc
                for doc in session.exec(
                    select(Document).where(col(Document.id).in_(page_ids))
                ).all()
            }
            docs = [by_id[doc_id] for doc_id in page_ids if doc_id in by_id]

            return {
                # The real corpus size -- NOT the page length. Reporting the
                # page length here once convinced an agent a 148-document
                # corpus had only 50 documents, and it declared a data
                # blocker without reading the rest.
                **page_envelope(total=int(total), offset=offset, returned=len(docs)),
                "documents": [
                    {
                        "id": str(d.id),
                        "title": d.title,
                        "mime_type": d.mime_type,
                        "chunk_count": d.chunk_count,
                        "processing_status": d.processing_status,
                        "processing_error": d.processing_error,
                        "has_original_blob": bool(d.original_blob_key),
                    }
                    for d in docs
                ],
            }

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def paged_collections(self) -> dict[str, PageSpec]:
        # A project corpus grows without bound, so this list is exactly the
        # kind the history bound will shorten. Declaring it means a shortened
        # page arrives with the call that fetches the rest instead of a note
        # that the remainder is unreachable.
        return {"documents": PageSpec(path="documents")}

    def is_read_only(self) -> bool:
        return True
