"""
Search and RAG endpoints.

Provides semantic search over ingested documents and RAG (Retrieval-Augmented
Generation) for grounded question answering.
"""

import logging
import uuid
from typing import TYPE_CHECKING, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.core.auth.base import AuthUser
from backend.core.vectors.collections import DOCUMENT_VECTOR_COLLECTION, document_vector_store

if TYPE_CHECKING:
    from backend.core.embeddings.base import EmbeddingProvider
    from backend.core.llm.config import AgentConfig
    from backend.core.vectors.base import VectorSearchResult, VectorStore

router = APIRouter(prefix="/search", tags=["search"])

logger = logging.getLogger(__name__)

_embedder: "EmbeddingProvider | None" = None
_vectors: "VectorStore | None" = None


def set_search_providers(embedder: "EmbeddingProvider", vectors: "VectorStore") -> None:
    global _embedder, _vectors
    _embedder = embedder
    _vectors = vectors


async def delete_document_chunk_vectors(chunk_ids: list[str]) -> int:
    """Delete these document chunks' vectors, with or without a search model.

    The document collection table is named without its vector size, so
    deleting by chunk id needs no model. Cleanup must not leave a deleted
    document's text in the index because the organization has since
    disconnected its model. A table never created holds nothing to delete.
    """
    import asyncpg

    if _vectors is None:
        raise RuntimeError("Search providers are set at application startup")
    if not chunk_ids:
        return 0
    delete_in_collection = getattr(_vectors, "delete_in_collection", None)
    if not callable(delete_in_collection):
        return await _vectors.delete(chunk_ids)
    try:
        return await delete_in_collection(DOCUMENT_VECTOR_COLLECTION, chunk_ids)
    except asyncpg.exceptions.UndefinedTableError:
        return 0


async def _search_chunks(
    query: str, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None, top_k: int
) -> list["VectorSearchResult"]:
    """Embed ``query`` and return the project's nearest document chunks.

    The shared embedder resolves the tenant's search model on this call, so
    one connected since startup is used at once. With none connected it
    raises ``AINotConfiguredError``, which the app returns as the 409
    ``ai_not_configured`` refusal.
    """
    if _embedder is None or _vectors is None:
        raise RuntimeError("Search providers are set at application startup")
    query_embedding = await _embedder.embed_query(query)
    return await document_vector_store(_vectors, len(query_embedding)).search(
        query_vector=query_embedding,
        top_k=top_k,
        filter_metadata={"project_id": str(project_id)},
        tenant_id=tenant_id,
    )


def _filter_revoked_results(raw_results):
    """Drop pgvector hits whose ``document_id`` has any revoked
    consent.

    Pulls the distinct document_ids from the hits' metadata and
    does ONE batched lookup against ``document_consents``. Hits
    without a resolvable ``document_id`` in metadata pass through —
    they're typically legacy indexer output from pre-consent
    fixtures; the gate doesn't retroactively punish those. Hits for
    documents still deleted (``document_id`` orphaned in the FK
    SET NULL sense) are surfaced unchanged because the compliance
    record exists only for documents that haven't been fully
    purged.
    """
    if not raw_results:
        return raw_results
    doc_ids: list[uuid.UUID] = []
    for r in raw_results:
        raw = r.metadata.get("document_id")
        if not raw:
            continue
        try:
            doc_ids.append(uuid.UUID(str(raw)))
        except (ValueError, TypeError):
            continue
    if not doc_ids:
        return raw_results

    from backend.api.deps import get_session
    from backend.modules.compliance.consent import revoked_document_ids

    with get_session() as session:
        blocked = revoked_document_ids(session, doc_ids)
    if not blocked:
        return raw_results
    blocked_str = {str(d) for d in blocked}
    return [r for r in raw_results if str(r.metadata.get("document_id") or "") not in blocked_str]


class SearchRequest(BaseModel):
    query: str
    project_id: uuid.UUID
    top_k: int = 10


class SearchResult(BaseModel):
    chunk_id: str
    score: float
    content: str
    filename: str
    chunk_index: int


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResult]


class RAGRequest(BaseModel):
    query: str
    project_id: uuid.UUID
    top_k: int = 5
    system_prompt: Optional[str] = None


class RAGResponse(BaseModel):
    answer: str
    sources: list[SearchResult]
    model: str
    tokens_used: int


@router.post("/query", response_model=SearchResponse)
async def search_documents(
    body: SearchRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> SearchResponse:
    """Semantic search over ingested documents.

    Embeds the query, searches pgvector for the nearest chunks,
    and returns ranked results filtered to the user's project.
    """
    from backend.api.deps import (
        ProjectPolicyOperation,
        get_session,
        record_project_disclosure,
        verify_project_access,
        verify_project_export_controls,
    )

    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="asset.read.content"
        )
        # Export-controls gate on both search endpoints.
        # A non-US-person caller with project access would
        # otherwise recover verbatim chunk text from an ITAR/EAR-
        # classified project via semantic search / RAG, bypassing
        # the document-level 403 at GET /documents/{id}/chunks.
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

    raw_results = await _search_chunks(
        body.query, project_id=body.project_id, tenant_id=project.tenant_id, top_k=body.top_k
    )

    # Filter out chunks from documents with any revoked
    # consent row. Without this, the document-level 403 on
    # /documents/{id} is bypassed the moment a researcher routes
    # through the semantic-search endpoint — they'd recover verbatim
    # text from the withdrawn document in the results.
    filtered_raw = _filter_revoked_results(raw_results)

    results = [
        SearchResult(
            chunk_id=r.id,
            score=r.score,
            content=r.content,
            filename=r.metadata.get("filename", ""),
            chunk_index=r.metadata.get("chunk_index", 0),
        )
        for r in filtered_raw
    ]

    # FERPA disclosure log. One event per query (not per
    # hit) — a single search session is a single §1232g(b)(4)
    # request for access. No-op on unprotected projects.
    with get_session() as session:
        record_project_disclosure(
            session=session,
            project_id=body.project_id,
            actor=user,
            asset_type="search_query",
            asset_id=body.project_id,
            details={
                "query": body.query[:500],
                "hit_count": len(results),
            },
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

    return SearchResponse(query=body.query, results=results)


_DEFAULT_SYSTEM_PROMPT = (
    "You are a research assistant. Answer the user's question based on the "
    "provided document excerpts. Be specific and cite which documents your "
    "answer comes from. If the excerpts don't contain enough information to "
    "answer, say so clearly."
)


@router.post("/rag", response_model=RAGResponse)
async def rag_query(
    body: RAGRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> RAGResponse:
    """Retrieval-Augmented Generation: search + LLM answer.

    Retrieves relevant chunks, then sends them to the LLM with the
    user's question to produce a grounded answer.
    """
    from backend.api.deps import (
        ProjectPolicyOperation,
        get_session,
        record_project_disclosure,
        verify_project_access,
        verify_project_export_controls,
    )

    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="asset.read.content"
        )
        # Export-controls gate on RAG — classified chunk
        # text would otherwise reach the LLM prompt + be quoted
        # back in ``answer`` / ``sources``.
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        # Before retrieval, so a workspace with no model is refused without
        # paying for an embedding call and a vector search first.
        agent = _answer_agent(session)

    raw_results = await _search_chunks(
        body.query, project_id=body.project_id, tenant_id=project.tenant_id, top_k=body.top_k
    )

    # Same consent filter as the semantic-search path. The
    # RAG answer would quote from withdrawn-document chunks via
    # the LLM prompt AND return them in ``sources`` — filter both
    # by dropping offending hits before the LLM call.
    raw_results = _filter_revoked_results(raw_results)

    # FERPA disclosure log for RAG — one event per query,
    # regardless of hit count. Covers the empty-result path too
    # because a researcher running a query against a FERPA-
    # protected project has still requested access to the record
    # set per §1232g(b)(4), even if the embedding returned nothing.
    with get_session() as session:
        record_project_disclosure(
            session=session,
            project_id=body.project_id,
            actor=user,
            asset_type="search_rag",
            asset_id=body.project_id,
            details={
                "query": body.query[:500],
                "hit_count": len(raw_results),
            },
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

    if not raw_results:
        return RAGResponse(
            answer="No relevant documents found for your query.",
            sources=[],
            model="",
            tokens_used=0,
        )

    sources = [
        SearchResult(
            chunk_id=r.id,
            score=r.score,
            content=r.content,
            filename=r.metadata.get("filename", ""),
            chunk_index=r.metadata.get("chunk_index", 0),
        )
        for r in raw_results
    ]

    # Build context from retrieved chunks
    context_parts = []
    for i, src in enumerate(sources, 1):
        context_parts.append(f"[Document {i}: {src.filename}]\n{src.content}")
    context = "\n\n".join(context_parts)

    system = body.system_prompt or _DEFAULT_SYSTEM_PROMPT

    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"Based on the following document excerpts:\n\n{context}\n\nQuestion: {body.query}"
            ),
        },
    ]

    answer, model, tokens_used = await _answer(agent, messages)
    return RAGResponse(answer=answer, sources=sources, model=model, tokens_used=tokens_used)


def _answer_agent(session) -> "AgentConfig":
    """The tenant's own agent model, from its AI settings.

    A customer-only tenant therefore answers on its own key.
    ``AINotConfiguredError`` propagates to the app's 409 handler.
    """
    from backend.core.llm.dispatch import get_active_agent
    from backend.modules.metering.customer_ai import AINotConfiguredError

    try:
        return get_active_agent(session)
    except AINotConfiguredError:
        raise
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def _answer(agent: "AgentConfig", messages: list[dict[str, str]]) -> tuple[str, str, int]:
    """Answer through the metered client, so every answer is admitted and
    billed like any other model call."""
    from backend.core.llm.client import make_async_chat_client

    client = make_async_chat_client(agent)
    try:
        response = await client.chat.completions.create(model=agent.model, messages=messages)
    finally:
        await client.close()
    usage = getattr(response, "usage", None)
    return (
        response.choices[0].message.content or "",
        str(getattr(response, "model", "") or agent.model),
        int(getattr(usage, "total_tokens", 0) or 0),
    )
