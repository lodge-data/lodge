"""Capability-scoped public ontology graph reads.

This module deliberately does not reuse authenticated project routes. A caller
must hold an active embed token explicitly issued with
``content_mode=interactive_network``. Responses are strict projections: they
omit every project, tenant, workspace, projection, entity, relationship, and
source identifier. Token-bound authenticated ciphertexts are the only node
handles the browser can return for a neighborhood query.

Reads run as the token's guest principal on a governed session, so row-level
security leaves out every record that principal may not read, and inside
``public_disclosure`` every read also requires the ``embed`` operation: the
window loader, the counts and the search drop embed-refused records before
anything is labelled or counted. The packed artifact is shared across tokens and
visitors, so a project whose graph records are restricted is refused it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV
from fastapi import APIRouter, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session, col, select

from backend.api.deps import get_session
from backend.api.embeds.public_graph_delivery import public_graph_binary_response
from backend.api.embeds.public_graph_window_payload import public_window_payload
from backend.api.network.projection_state import _projection_status
from backend.api.network.projection_stats import projected_network_type_counts
from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import (
    load_projected_graph_window,
    projection_window_meta,
)
from backend.core.network.projections.gated_counts import (
    gated_projection_counts,
    project_has_record_access,
)
from backend.core.security.sql_safety import escape_ilike
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.knowledge.entities import Entity
from backend.models.publishing import PublishedDataset
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets.types import AssetKind
from backend.modules.embeds import EmbedRedeemError, embed_reader_scope
from backend.modules.permissions.data_access.public_embed import public_embed_denials
from backend.modules.permissions.disclosure import public_disclosure

router = APIRouter()
logger = logging.getLogger(__name__)

_PUBLIC_GRAPH_REQUESTS_PER_MINUTE = 120
_MAX_FILTER_VALUES = 32
_MAX_NODE_HANDLE_LENGTH = 256
_RATE_LIMIT_NAMESPACE = "lodge:ratelimit:public_graph"
#: The refusal code of a packed artifact that public release would have to filter.
PUBLIC_GRAPH_RESTRICTED = "public_graph_restricted"


@dataclass(frozen=True)
class PublicGraphScope:
    token: AssetEmbedToken
    publication: PublishedDataset
    projection: NetworkGraphProjection


class PublicGraphUnavailableError(LookupError):
    """Opaque public-graph scope or capability failure."""


class PublicGraphSearchRequest(BaseModel):
    q: str = Field(min_length=2, max_length=100)
    limit: int = Field(default=12, ge=1, le=20)


class PublicNodeCodec:
    """Token-bound authenticated encryption for public entity handles."""

    def __init__(self, token: AssetEmbedToken) -> None:
        key_material = f"{settings.secret_key}:public-graph:{token.id}:{token.token_hash}".encode()
        self._cipher = AESSIV(hashlib.sha512(key_material).digest())
        self._associated_data = [b"lodge-public-graph-node-v1"]

    def encode(self, entity_id: uuid.UUID) -> str:
        return self.encode_packed(entity_id.bytes).hex()

    def encode_packed(self, entity_bytes: bytes) -> bytes:
        if len(entity_bytes) != 16:
            raise ValueError("entity identifier must be 16 bytes")
        return self._cipher.encrypt(entity_bytes, self._associated_data)

    def decode(self, handle: str) -> uuid.UUID:
        if not handle or len(handle) > _MAX_NODE_HANDLE_LENGTH:
            raise PublicGraphUnavailableError("invalid node handle")
        try:
            encrypted = bytes.fromhex(handle)
            raw = self._cipher.decrypt(encrypted, self._associated_data)
            if len(raw) != 16:
                raise PublicGraphUnavailableError("invalid node handle")
            return uuid.UUID(bytes=raw)
        except (InvalidTag, ValueError) as exc:
            raise PublicGraphUnavailableError("invalid node handle") from exc


@router.get("/{token}/graph/binary")
async def get_public_graph_binary(
    token: str,
    mode: Literal["overview", "full"] = Query(default="full"),
    if_none_match: str | None = Header(default=None),
    accept_encoding: str | None = Header(default=None),
) -> Response:
    """Return the released projection through the production packed format."""

    return await asyncio.to_thread(
        lambda: _build_public_binary_graph_response(
            token,
            mode,
            if_none_match,
            accept_encoding,
        )
    )


@router.get("/{token}/graph")
def get_public_graph(
    token: str,
    entity_types: list[str] = Query(default=[]),
    relationship_types: list[str] = Query(default=[]),
    min_mention_count: int = Query(default=1, ge=1, le=1_000_000),
    max_nodes: int = Query(default=750, ge=25, le=2500),
    max_edges: int = Query(default=4000, ge=0, le=10_000),
    center: str | None = Query(default=None, max_length=_MAX_NODE_HANDLE_LENGTH),
    hops: int = Query(default=1, ge=0, le=3),
) -> JSONResponse:
    """Return one bounded, public-safe graph window."""

    _validate_filters(entity_types, relationship_types)
    with (
        get_session() as session,
        _public_graph_scope_or_404(session, token) as scope,
        public_disclosure(),
    ):
        _enforce_rate_limit(scope.token)
        codec = PublicNodeCodec(scope.token)
        try:
            center_entity_id = codec.decode(center) if center else None
        except PublicGraphUnavailableError as exc:
            raise HTTPException(status_code=404, detail="embed not found") from exc
        try:
            window = load_projected_graph_window(
                session,
                projection=scope.projection,
                max_nodes=max_nodes,
                max_edges=max_edges,
                entity_types=entity_types,
                relationship_types=relationship_types,
                min_mention_count=min_mention_count,
                center_entity_ids=([center_entity_id] if center_entity_id is not None else None),
                hops=hops,
            )
            type_counts, relationship_type_counts = projected_network_type_counts(
                session, projection=scope.projection
            )
            counts = gated_projection_counts(session, scope.projection)
        except HTTPException as exc:
            from backend.api.embeds.public_graph_analysis import public_analysis_pending

            raise public_analysis_pending(exc, token) from exc
        body = public_window_payload(
            scope,
            codec,
            window.nodes,
            window.edges,
            projection_window_meta(window),
            type_counts=type_counts["items"],
            relationship_type_counts=relationship_type_counts["items"],
            counts=counts,
        )
        body["meta"]["type_counts_page"] = type_counts["page"]
        body["meta"]["relationship_type_counts_page"] = relationship_type_counts["page"]
    return JSONResponse(
        content=body,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{token}/graph/search")
def search_public_graph(
    token: str,
    body: PublicGraphSearchRequest,
) -> JSONResponse:
    """Search the released graph without logging query text in the URL."""

    query = body.q.strip()
    if len(query) < 2:
        raise HTTPException(status_code=422, detail="search requires at least 2 characters")
    with (
        get_session() as session,
        _public_graph_scope_or_404(session, token) as scope,
        public_disclosure(),
    ):
        _enforce_rate_limit(scope.token)
        rows = _search_projection_entities(
            session,
            scope=scope,
            query=query,
            limit=body.limit,
        )
        denials = public_embed_denials(
            session,
            scope.publication.project_id,
            AssetKind.ENTITY,
            [entity.id for entity in rows],
        )
        codec = PublicNodeCodec(scope.token)
        results = []
        for entity in rows:
            withheld = denials.get(entity.id, frozenset())
            if "" in withheld or "canonical_name" in withheld:
                continue
            label = entity.canonical_name
            if not isinstance(label, str) or not label.strip():
                continue
            results.append(
                {
                    "id": codec.encode(entity.id),
                    "canonical_name": label,
                    "entity_type": entity.entity_type,
                    "mention_count": (
                        0 if "mention_count" in withheld else entity.mention_count or 0
                    ),
                }
            )
    return JSONResponse(
        content={"results": results},
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@contextmanager
def _public_graph_scope_or_404(session: Session, plaintext: str) -> Iterator[PublicGraphScope]:
    try:
        with embed_reader_scope(session, plaintext=plaintext) as token:
            if token.content_mode != "interactive_network":
                raise PublicGraphUnavailableError("interactive capability missing")
            publication = session.get(PublishedDataset, token.asset_id)
            if publication is None:
                raise PublicGraphUnavailableError("publication missing")
            payload = publication.payload if isinstance(publication.payload, dict) else {}
            if (
                token.asset_kind != "published_dataset"
                or publication.source_type != "network"
                or payload.get("source_kind") != "entities"
                or publication.source_id is None
                or publication.tenant_id != token.tenant_id
            ):
                raise PublicGraphUnavailableError("publication is not an entity graph")
            workspace = session.get(NetworkWorkspace, publication.source_id)
            if (
                workspace is None
                or workspace.project_id != publication.project_id
                or workspace.tenant_id != publication.tenant_id
                or workspace.source_type != "entities"
            ):
                raise PublicGraphUnavailableError("workspace binding mismatch")
            projection, projection_status, _ = _projection_status(
                session,
                project_id=publication.project_id,
                tenant_id=publication.tenant_id,
            )
            if projection is None or projection_status != "fresh":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The published graph is refreshing. Try again shortly.",
                )
            yield PublicGraphScope(
                token=token,
                publication=publication,
                projection=projection,
            )
    except EmbedRedeemError as exc:
        raise HTTPException(status_code=404, detail="embed not found") from exc
    except PublicGraphUnavailableError as exc:
        raise HTTPException(status_code=404, detail="embed not found") from exc


def _build_public_binary_graph_response(
    plaintext: str,
    mode: Literal["overview", "full"],
    if_none_match: str | None,
    accept_encoding: str | None,
) -> Response:
    with get_session() as session, _public_graph_scope_or_404(session, plaintext) as scope:
        _enforce_rate_limit(scope.token)
        if project_has_record_access(session, scope.publication.project_id):
            # The packed artifact is shared by every visitor of every token and
            # is keyed on graph topology only, so it cannot follow a record or
            # embed restriction. The bounded window and search reads above are
            # filtered per request and remain available.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": PUBLIC_GRAPH_RESTRICTED,
                    "message": (
                        "This project restricts what a public embed may show, so its "
                        "packed graph is not available. Use the graph window instead."
                    ),
                },
                headers={"Cache-Control": "private, no-store"},
            )
        with tenant_scope(scope.publication.tenant_id):
            response = public_graph_binary_response(
                session,
                scope=scope,
                mode=mode,
                if_none_match=if_none_match,
            )
        session.commit()
        return response


def _validate_filters(entity_types: list[str], relationship_types: list[str]) -> None:
    if len(entity_types) > _MAX_FILTER_VALUES or len(relationship_types) > _MAX_FILTER_VALUES:
        raise HTTPException(status_code=422, detail="too many graph filter values")
    for value in [*entity_types, *relationship_types]:
        if not value or len(value) > 80:
            raise HTTPException(status_code=422, detail="invalid graph filter value")


def _search_projection_entities(
    session: Session,
    *,
    scope: PublicGraphScope,
    query: str,
    limit: int,
) -> list[Entity]:
    safe_query = escape_ilike(query.lower())
    params: dict[str, object] = {
        "projection_id": scope.projection.id,
        "project_id": scope.publication.project_id,
        "tenant_id": scope.publication.tenant_id,
        "needle": query.lower(),
        "contains": f"%{safe_query}%",
        "prefix": f"{safe_query}%",
        "word_prefix": f"% {safe_query}%",
        "limit": limit,
    }
    result_ids = [
        row.entity_id
        for row in session.execute(
            _public_search_sql(),
            params,
        ).all()
    ]
    if not result_ids:
        return []
    entities = session.exec(
        select(Entity)
        .where(col(Entity.id).in_(result_ids))
        .where(Entity.project_id == scope.publication.project_id)
        .where(
            Entity.tenant_id == scope.publication.tenant_id
            if scope.publication.tenant_id is not None
            else col(Entity.tenant_id).is_(None)
        )
        .where(col(Entity.archived_at).is_(None))
    ).all()
    by_id = {entity.id: entity for entity in entities}
    return [by_id[entity_id] for entity_id in result_ids if entity_id in by_id]


def _public_search_sql():
    return text(
        """
        SELECT search.entity_id
        FROM entity_search_terms search
        JOIN network_graph_projection_nodes projected
          ON projected.entity_id = search.entity_id
         AND projected.projection_id = :projection_id
        JOIN entities entity_row ON entity_row.id = search.entity_id
        WHERE search.project_id = :project_id
          AND search.archived_at IS NULL
          AND lower(search.search_text) ILIKE :contains ESCAPE '\\'
        GROUP BY search.entity_id
        ORDER BY
          min(
            CASE
              WHEN lower(search.search_text) = :needle THEN 0
              WHEN lower(search.search_text) LIKE :prefix ESCAPE '\\' THEN 1
              WHEN lower(search.search_text) LIKE :word_prefix ESCAPE '\\' THEN 2
              ELSE 3
            END
          ) ASC,
          max(similarity(lower(search.search_text), :needle)) DESC,
          max(search.mention_count) DESC,
          min(search.search_text) ASC
        LIMIT :limit
        """
    ).bindparams(
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
    )


def _enforce_rate_limit(token: AssetEmbedToken) -> None:
    current = time.time()
    minute = int(current // 60)
    key = f"{_RATE_LIMIT_NAMESPACE}:{token.id}:{minute}"
    try:
        from backend.core.clients.redis import get_redis

        client = get_redis()
        pipe = client.pipeline(transaction=False)
        pipe.incr(key)
        pipe.expire(key, 70, nx=True)
        count, _ = pipe.execute()
    except Exception as exc:  # noqa: BLE001
        # Nginx still enforces the deployment-wide IP limit. Availability of a
        # released graph should not depend on Redis, but the failure is visible.
        logger.warning("public graph token limiter unavailable: %s", exc)
        return
    if int(count) > _PUBLIC_GRAPH_REQUESTS_PER_MINUTE:
        retry_after = max(1, 60 - int(current % 60))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="public graph request limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )


__all__ = [
    "PUBLIC_GRAPH_RESTRICTED",
    "PublicGraphUnavailableError",
    "PublicNodeCodec",
    "router",
]
