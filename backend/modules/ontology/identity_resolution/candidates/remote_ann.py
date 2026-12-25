"""Batched remote ANN retrieval for large resolution scopes."""

from __future__ import annotations

import array
import hashlib
import json
import os
import struct
import sys
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

import httpx
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ann_wire import (
    INDEX_HEADER,
    INDEX_MAGIC,
    INDEX_RECORD,
    PAIR_RECORD,
    RESULT_HEADER,
    iter_result_pairs,
    result_saturated_indices,
)
from backend.core.io.http_body import BoundedBodyTransport
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION
from backend.modules.ontology.identity_resolution.candidates.embedding_custody import (
    context_from_row,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_scope_sql import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    embedding_stored_type_predicate,
    embedding_tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
    type_scope_predicate,
)

_METADATA_STREAM_BATCH_SIZE = 4096
# The index description is a small JSON object (digest, count) and the upload
# answer is a status; 1 MiB is far beyond either and stops a compressed bomb.
_INDEX_CONTROL_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class EmbeddingNeighbor:
    left_id: uuid.UUID
    left_canonical_id: uuid.UUID
    right_id: uuid.UUID
    right_canonical_id: uuid.UUID
    distance: float


@dataclass(frozen=True)
class RemoteAnnNeighbors:
    rows: Iterable[EmbeddingNeighbor]
    saturated_entity_ids: set[uuid.UUID]
    embedded_entities: int
    source_entities: int
    cache_hit: bool
    model_inputs: list[dict] | None = None


@dataclass(frozen=True)
class _EmbeddingMetadata:
    entity_id: uuid.UUID
    canonical_entity_id: uuid.UUID
    rendered_hash: str
    is_active: bool
    is_source: bool
    input_context: dict | None = None


def remote_embedding_neighbors(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    model_version: str,
    scope: TypeCandidateScope,
    active_revision_id: uuid.UUID | None,
    base_url: str,
    api_key_env: str,
    safety_cap: int,
    max_distance: float,
    batch_size: int,
    shard_count: int,
    shard_index: int,
    source_frontier_entity_ids: set[uuid.UUID] | None,
    validate_model_inputs: Callable[[list[dict]], None] | None = None,
) -> RemoteAnnNeighbors:
    metadata = _load_embedding_metadata(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        model_version=model_version,
        scope=scope,
        active_revision_id=active_revision_id,
        shard_count=shard_count,
        shard_index=shard_index,
        source_frontier_entity_ids=source_frontier_entity_ids,
        include_input_context=validate_model_inputs is not None,
    )
    model_inputs = (
        [row.input_context for row in metadata if row.input_context is not None]
        if validate_model_inputs is not None
        else None
    )
    if validate_model_inputs is not None:
        assert model_inputs is not None
        validate_model_inputs(model_inputs)
    if not metadata:
        return RemoteAnnNeighbors([], set(), 0, 0, False, model_inputs)

    digest = _metadata_digest(metadata)
    index_id = _index_id(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        model_version=model_version,
        scope=scope,
    )
    endpoint = f"{base_url.rstrip('/')}/vector-indexes/{index_id}"
    headers = _headers(api_key_env)
    timeout = httpx.Timeout(connect=10.0, read=900.0, write=900.0, pool=10.0)
    source_indices = [index for index, row in enumerate(metadata) if row.is_source]
    search_max_bytes = _search_result_max_bytes(source_count=len(source_indices), top_k=safety_cap)

    def body_limit(request: httpx.Request) -> int:
        if request.url.path.endswith("/search"):
            return search_max_bytes
        return _INDEX_CONTROL_MAX_BYTES

    with httpx.Client(
        timeout=timeout, headers=headers, transport=BoundedBodyTransport(body_limit)
    ) as client:
        description = client.get(endpoint)
        cache_hit = (
            description.status_code == 200
            and description.json().get("digest") == digest
            and description.json().get("count") == len(metadata)
        )
        if not cache_hit:
            vectors = _load_vector_bytes(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                model_version=model_version,
                scope=scope,
                expected_count=len(metadata),
                expected_metadata=metadata if validate_model_inputs is not None else None,
            )
            if validate_model_inputs is not None:
                assert model_inputs is not None
                validate_model_inputs(model_inputs)
            upload = client.put(
                endpoint,
                headers={"x-lodge-index-digest": digest},
                content=_IndexUploadStream(
                    count=len(metadata),
                    dimension=EMBEDDING_DIMENSION,
                    vector_bytes=vectors,
                ),
            )
            upload.raise_for_status()
        active_indices = [index for index, row in enumerate(metadata) if row.is_active]
        excluded_indices = [index for index, row in enumerate(metadata) if not row.is_active]
        if validate_model_inputs is not None:
            assert model_inputs is not None
            validate_model_inputs(model_inputs)
        response = client.post(
            f"{endpoint}/search",
            json={
                "digest": digest,
                "top_k": safety_cap,
                "max_distance": max_distance,
                "source_indices": (None if source_indices == active_indices else source_indices),
                "excluded_indices": excluded_indices,
                "batch_size": max(1, min(batch_size, 4096)),
            },
        )
        response.raise_for_status()
    payload = response.content
    return RemoteAnnNeighbors(
        rows=_iter_embedding_neighbors(payload, metadata),
        saturated_entity_ids={
            metadata[index].entity_id for index in result_saturated_indices(payload)
        },
        embedded_entities=len(active_indices),
        source_entities=len(source_indices),
        cache_hit=cache_hit,
        model_inputs=model_inputs,
    )


def _search_result_max_bytes(*, source_count: int, top_k: int) -> int:
    """The largest search result the service can legitimately return.

    The result holds at most ``top_k`` neighbor pairs and one saturation
    record per source, so anything longer is malformed and is refused before
    it is decoded.
    """
    per_source = top_k * PAIR_RECORD.size + INDEX_RECORD.size
    return RESULT_HEADER.size + source_count * per_source


def _iter_embedding_neighbors(
    payload: bytes,
    metadata: list[_EmbeddingMetadata],
) -> Iterator[EmbeddingNeighbor]:
    for source_index, target_index, distance in iter_result_pairs(payload):
        source = metadata[source_index]
        target = metadata[target_index]
        yield EmbeddingNeighbor(
            left_id=source.entity_id,
            left_canonical_id=source.canonical_entity_id,
            right_id=target.entity_id,
            right_canonical_id=target.canonical_entity_id,
            distance=distance,
        )


def _load_embedding_metadata(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    model_version: str,
    scope: TypeCandidateScope,
    active_revision_id: uuid.UUID | None,
    shard_count: int,
    shard_index: int,
    source_frontier_entity_ids: set[uuid.UUID] | None,
    include_input_context: bool = False,
) -> list[_EmbeddingMetadata]:
    tenant_predicate = embedding_tenant_predicate_sql(tenant_id)
    frontier_predicate = (
        "TRUE"
        if source_frontier_entity_ids is None
        else "COALESCE(membership.canonical_entity_id, embedding.entity_id) "
        "= ANY(CAST(:source_frontier_entity_ids AS uuid[]))"
    )
    custody_columns = (
        ", embedding.entity_id AS input_entity_id, "
        "embedding.inference_request_id AS input_request_id, "
        "embedding.rendered_hash AS input_rendered_hash, "
        "encode(sha256(vector_send(embedding.embedding)), 'hex') AS input_vector_sha256, "
        "embedding.project_branch_id AS input_branch_id"
        if include_input_context
        else ""
    )
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True)}
            SELECT
                embedding.entity_id,
                COALESCE(membership.canonical_entity_id, embedding.entity_id)
                    AS canonical_entity_id,
                embedding.rendered_hash,
                entity.archived_at IS NULL AS is_active,
                (
                    entity.archived_at IS NULL
                    AND {frontier_predicate}
                    AND (
                        :shard_count = 1
                        OR (((hashtext(embedding.entity_id::text) % :shard_count)
                            + :shard_count) % :shard_count) = :shard_index
                    )
                ) AS is_source {custody_columns}
            FROM entity_embeddings embedding
            JOIN entities entity ON entity.id = embedding.entity_id
            LEFT JOIN effective_revision_memberships membership
              ON membership.member_entity_id = embedding.entity_id
            WHERE embedding.project_id = :project_id
              AND {embedding_stored_type_predicate("embedding")}
              AND embedding.model_version = :model_version
              AND {branch_overlay_predicate_sql("embedding", table="entity_embeddings")}
              AND {tenant_predicate.format(alias="embedding")}
              AND entity.project_id = :project_id
              AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
              AND {type_scope_predicate("entity")}
              AND entity.archived_at IS NULL
              AND {tenant_predicate.format(alias="entity")}
            ORDER BY embedding.entity_id
            """
        ).execution_options(
            stream_results=True,
            yield_per=_METADATA_STREAM_BATCH_SIZE,
        ),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "model_version": model_version,
            "active_revision_id": active_revision_id,
            "shard_count": shard_count,
            "shard_index": shard_index,
            "source_frontier_entity_ids": (
                sorted(source_frontier_entity_ids)
                if source_frontier_entity_ids is not None
                else None
            ),
            **scope.sql_params(),
            **branch_scope_sql_params(),
        },
    )
    return [
        _EmbeddingMetadata(
            entity_id=row.entity_id,
            canonical_entity_id=row.canonical_entity_id,
            rendered_hash=str(row.rendered_hash),
            is_active=bool(row.is_active),
            is_source=bool(row.is_source),
            input_context=context_from_row(row) if include_input_context else None,
        )
        for row in rows
    ]


def _load_vector_bytes(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    model_version: str,
    scope: TypeCandidateScope,
    expected_count: int,
    expected_metadata: list[_EmbeddingMetadata] | None = None,
) -> bytearray:
    tenant_predicate = embedding_tenant_predicate_sql(tenant_id)
    rows = session.execute(
        text(
            f"""
            SELECT vector_send(embedding.embedding) AS vector_bytes,
                   embedding.entity_id, embedding.rendered_hash,
                   embedding.inference_request_id, embedding.project_branch_id
            FROM entity_embeddings embedding
            JOIN entities entity ON entity.id = embedding.entity_id
            WHERE embedding.project_id = :project_id
              AND {embedding_stored_type_predicate("embedding")}
              AND embedding.model_version = :model_version
              AND {branch_overlay_predicate_sql("embedding", table="entity_embeddings")}
              AND {tenant_predicate.format(alias="embedding")}
              AND entity.project_id = :project_id
              AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
              AND {type_scope_predicate("entity")}
              AND entity.archived_at IS NULL
              AND {tenant_predicate.format(alias="entity")}
            ORDER BY embedding.entity_id
            """
        ).execution_options(stream_results=True, yield_per=256),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "model_version": model_version,
            **scope.sql_params(),
            **branch_scope_sql_params(),
        },
    )
    expected_vector_bytes = EMBEDDING_DIMENSION * 4
    payload = bytearray(expected_count * expected_vector_bytes)
    offset = 0
    for index, row in enumerate(rows):
        if expected_metadata is not None:
            expected = (
                expected_metadata[index].input_context if index < len(expected_metadata) else None
            )
            actual = {
                "entity_id": str(row.entity_id),
                "request_id": str(row.inference_request_id) if row.inference_request_id else None,
                "rendered_hash": row.rendered_hash,
                "vector_sha256": hashlib.sha256(bytes(row.vector_bytes)).hexdigest(),
                "project_branch_id": str(row.project_branch_id) if row.project_branch_id else None,
            }
            if actual != expected:
                raise ValueError(
                    "Embedding inputs changed while preparing the ANN index; retry the run"
                )
        vector = _pgvector_binary_to_little_endian(row.vector_bytes)
        end = offset + len(vector)
        if end > len(payload):
            raise ValueError("embedding query returned more vectors than metadata")
        payload[offset:end] = vector
        offset = end
    if offset != len(payload):
        raise ValueError(
            f"embedding query returned {offset // expected_vector_bytes} vectors; "
            f"expected {expected_count}"
        )
    return payload


class _IndexUploadStream:
    """Seekable virtual payload so HTTPX emits Content-Length without a full copy."""

    _ITER_CHUNK_SIZE = 8 * 1024 * 1024

    def __init__(
        self,
        *,
        count: int,
        dimension: int,
        vector_bytes: bytes | bytearray | memoryview,
    ) -> None:
        expected = count * dimension * 4
        if len(vector_bytes) != expected:
            raise ValueError(f"expected {expected} vector bytes, received {len(vector_bytes)}")
        self._header = INDEX_HEADER.pack(INDEX_MAGIC, count, dimension)
        self._vectors = memoryview(vector_bytes)
        self._position = 0
        self._length = len(self._header) + len(self._vectors)

    def __iter__(self) -> Iterator[bytes]:
        while chunk := self.read(self._ITER_CHUNK_SIZE):
            yield chunk

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = self._length - self._position
        start = self._position
        end = min(start + size, self._length)
        self._position = end
        header_size = len(self._header)
        if start >= end:
            return b""
        if end <= header_size:
            return self._header[start:end]
        if start >= header_size:
            return bytes(self._vectors[start - header_size : end - header_size])
        return self._header[start:] + bytes(self._vectors[: end - header_size])

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_SET:
            position = offset
        elif whence == os.SEEK_CUR:
            position = self._position + offset
        elif whence == os.SEEK_END:
            position = self._length + offset
        else:
            raise ValueError("invalid ANN upload seek mode")
        if position < 0:
            raise ValueError("negative ANN upload seek position")
        self._position = position
        return position


def _pgvector_binary_to_little_endian(raw: bytes | memoryview) -> bytes:
    """Convert pgvector's network-order binary payload without Python floats."""

    value = memoryview(raw)
    if len(value) < 4:
        raise ValueError("pgvector binary payload is truncated")
    dimension, reserved = struct.unpack_from("!HH", value)
    if dimension != EMBEDDING_DIMENSION or reserved != 0:
        raise ValueError("pgvector binary payload has an unexpected header")
    vector_bytes = value[4:]
    if len(vector_bytes) != EMBEDDING_DIMENSION * 4:
        raise ValueError("pgvector binary payload has an unexpected length")
    if sys.byteorder == "big":
        return bytes(vector_bytes)
    words = array.array("f")
    words.frombytes(vector_bytes)
    words.byteswap()
    return words.tobytes()


def _metadata_digest(metadata: list[_EmbeddingMetadata]) -> str:
    digest = hashlib.sha256()
    for row in metadata:
        digest.update(row.entity_id.bytes)
        digest.update(row.rendered_hash.encode("ascii"))
        if row.input_context is not None:
            digest.update(
                json.dumps(row.input_context, sort_keys=True, separators=(",", ":")).encode()
            )
    return digest.hexdigest()


def _index_id(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    model_version: str,
    scope: TypeCandidateScope,
) -> str:
    identity = "|".join(
        [
            str(tenant_id or "world"),
            str(project_id),
            str(project_branch_id or "main"),
            model_version,
            *scope.comparable,
            "all-world" if scope.all_world else "concrete",
            *scope.excluded_non_world,
        ]
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def _headers(api_key_env: str) -> dict[str, str]:
    api_key = os.environ.get(api_key_env, "").strip() if api_key_env else ""
    return {"authorization": f"Bearer {api_key}"} if api_key else {}


__all__ = ["EmbeddingNeighbor", "RemoteAnnNeighbors", "remote_embedding_neighbors"]
