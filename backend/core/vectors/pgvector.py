import asyncio
import json
import uuid
from typing import Optional

import asyncpg

from backend.config import settings
from backend.core.db.async_access import initialize_runtime_connection, setup_access_connection
from backend.core.project_branches.namespace import (
    BRANCH_NAMESPACE_FIELD,
    LOGICAL_ID_FIELD,
    branch_owned_physical_id,
    current_project_branch_namespace,
    exact_branch_filter,
    visible_project_branch_namespaces,
)
from backend.core.security.sql_safety import quote_ident, validate_identifier
from backend.core.vectors.base import VectorRecord, VectorSearchResult, VectorStore

PGVECTOR_IVFFLAT_MAX_DIMENSIONS = 2000


class PgVectorStore(VectorStore):
    def __init__(
        self,
        connection_string: str | None = None,
        *,
        min_size: int = 2,
        max_size: int = 10,
    ):
        self._dsn = connection_string or settings.pgvector_connection_string
        self._pool: Optional[asyncpg.Pool] = None
        self._collection: str = "vector_store"
        self._dimension: int = 1536
        self._pool_lock = asyncio.Lock()
        # Pool sizing is caller-tunable: a single-process API server wants a
        # larger shared pool, but a multi-threaded worker builds one store per
        # thread, so a big pool there multiplies into hundreds of idle backends.
        self._min_size = min_size
        self._max_size = max_size

    async def _get_pool(self) -> asyncpg.Pool:
        async with self._pool_lock:
            if self._pool is None:
                self._pool = await asyncpg.create_pool(
                    dsn=self._dsn,
                    min_size=self._min_size,
                    max_size=self._max_size,
                    setup=self._connection_setup(),
                    init=self._connection_init(),
                )
            return self._pool

    def _connection_setup(self):
        return setup_access_connection

    def _connection_init(self):
        return initialize_runtime_connection

    def terminate(self) -> None:
        """Synchronously force-close the pool's connections.

        Used to dispose a store whose event loop has gone away (the async
        ``close`` can't run without a live loop). asyncpg's ``terminate`` closes
        each connection's transport directly, so a rebuilt pipeline's stale
        store no longer leaks idle backends against the database's connection
        cap.
        """
        if self._pool is not None:
            self._pool.terminate()
            self._pool = None

    def collection(self, name: str, dimension: int) -> VectorStore:
        from backend.core.vectors.collection_vector_store import CollectionVectorStore

        validate_identifier(name, "collection name")
        if not isinstance(dimension, int) or dimension <= 0:
            raise ValueError(f"dimension must be a positive int, got {dimension!r}")
        return CollectionVectorStore(self, name, dimension)

    async def ensure_collection_exists(self, name: str, dimension: int) -> None:
        validate_identifier(name, "collection name")
        if not isinstance(dimension, int) or dimension <= 0:
            raise ValueError(f"dimension must be a positive int, got {dimension!r}")
        # `idx_<name>_embedding` passes the same regex because `name` already did.
        validate_identifier(f"idx_{name}_embedding", "index name")
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            # Collection tables are schema objects; the runtime role owns none,
            # so creation and indexing go through the owner-privileged function
            # from migration 0630, which accepts only collection-shaped tables.
            await conn.execute(
                "SELECT lodge_ensure_vector_collection($1, $2, $3)",
                name,
                dimension,
                PGVECTOR_IVFFLAT_MAX_DIMENSIONS,
            )

    async def ensure_collection(self, name: str, dimension: int) -> None:
        """Legacy mutable collection selector.

        New code should prefer ``collection(name, dimension)`` so operations
        stay pinned to a single table and cannot be changed by another caller.
        """
        await self.ensure_collection_exists(name, dimension)
        self._collection = name
        self._dimension = dimension

    async def upsert(self, records: list[VectorRecord]) -> int:
        return await self.upsert_in_collection(self._collection, records)

    async def upsert_in_collection(self, collection: str, records: list[VectorRecord]) -> int:
        if not records:
            return 0
        validate_identifier(collection, "collection name")
        pool = await self._get_pool()
        table = quote_ident(collection)
        args = [
            (
                branch_owned_physical_id(r.id),
                "[" + ",".join(str(v) for v in r.embedding) + "]",
                json.dumps(
                    {
                        **r.metadata,
                        BRANCH_NAMESPACE_FIELD: current_project_branch_namespace(),
                        LOGICAL_ID_FIELD: r.id,
                    }
                ),
                r.content,
            )
            for r in records
        ]
        # `table` is validated and quoted above; values use $-params.
        upsert_sql = (
            f"INSERT INTO {table} (id, embedding, metadata, content) "
            "VALUES ($1, $2::vector, $3::jsonb, $4) "
            "ON CONFLICT (id) DO UPDATE SET "
            "embedding = EXCLUDED.embedding, "
            "metadata = EXCLUDED.metadata, "
            "content = EXCLUDED.content"
        )
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.executemany(upsert_sql, args)  # noqa: E501  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        return len(records)

    async def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        filter_metadata: Optional[dict] = None,
        tenant_id: Optional[uuid.UUID] = None,
    ) -> list[VectorSearchResult]:
        return await self.search_in_collection(
            self._collection,
            query_vector,
            top_k,
            filter_metadata,
            tenant_id,
        )

    async def search_in_collection(
        self,
        collection: str,
        query_vector: list[float],
        top_k: int = 10,
        filter_metadata: Optional[dict] = None,
        tenant_id: Optional[uuid.UUID] = None,
    ) -> list[VectorSearchResult]:
        validate_identifier(collection, "collection name")
        pool = await self._get_pool()
        table = quote_ident(collection)
        embedding_str = "[" + ",".join(str(v) for v in query_vector) + "]"

        merged: dict = dict(filter_metadata) if filter_metadata else {}
        if tenant_id is not None:
            merged["tenant_id"] = str(tenant_id)

        # Fail closed: reject searches that have neither a tenant_id
        # nor a project_id predicate. An unscoped search would return
        # rows across every tenant, which is exactly the regression
        # this filter exists to prevent.
        if "tenant_id" not in merged and "project_id" not in merged:
            raise ValueError(
                "VectorStore.search requires tenant_id, project_id, or both — "
                "an unscoped search would leak across tenants."
            )

        if not isinstance(top_k, int) or top_k < 1:
            raise ValueError("top_k must be a positive integer")
        for key in merged:
            validate_identifier(key, "metadata filter key")
        params = [
            embedding_str,
            top_k,
            collection,
            json.dumps({key: str(value) for key, value in merged.items()}),
            list(visible_project_branch_namespaces()),
        ]

        query = f"""
            SELECT id, 1 - (embedding <=> $1::vector) AS score, metadata, content
            FROM {table}
            WHERE id = ANY(ARRAY(SELECT lodge_vector_candidate_ids(
                $3, $1::vector, $4::jsonb, $5::text[], $2
            )))
            ORDER BY embedding <=> $1::vector
            LIMIT $2
        """  # nosec B608 -- table/column names validated, data values parameterized

        async with pool.acquire() as conn:
            rows = await conn.fetch(query, *params)

        results = []
        for row in rows:
            meta = (
                json.loads(row["metadata"])
                if isinstance(row["metadata"], str)
                else dict(row["metadata"])
            )
            results.append(
                VectorSearchResult(
                    id=str(meta.get(LOGICAL_ID_FIELD) or row["id"]),
                    score=float(row["score"]),
                    metadata=meta,
                    content=row["content"],
                )
            )
        return results

    async def delete(self, ids: list[str]) -> int:
        return await self.delete_in_collection(self._collection, ids)

    async def delete_in_collection(self, collection: str, ids: list[str]) -> int:
        if not ids:
            return 0
        validate_identifier(collection, "collection name")
        pool = await self._get_pool()
        table = quote_ident(collection)
        physical_ids = [branch_owned_physical_id(record_id) for record_id in ids]
        delete_sql = (
            f"DELETE FROM {table} WHERE id = ANY($1::text[]) "
            f"AND metadata->>'{BRANCH_NAMESPACE_FIELD}' = $2"
        )
        async with pool.acquire() as conn:
            result = await conn.execute(  # noqa: E501  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                delete_sql,
                physical_ids,
                current_project_branch_namespace(),
            )
            return int(result.split()[-1])

    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        return await self.delete_by_metadata_in_collection(self._collection, filter_metadata)

    async def delete_by_metadata_in_collection(
        self,
        collection: str,
        filter_metadata: dict,
    ) -> int:
        # Empty filter would delete every row — refuse rather than
        # silently truncate the collection. Asset compute fns must
        # always pass at least one predicate.
        if not filter_metadata:
            raise ValueError(
                "delete_by_metadata requires at least one filter key — "
                "empty dict would wipe the collection."
            )
        validate_identifier(collection, "collection name")
        pool = await self._get_pool()
        table = quote_ident(collection)
        # Each metadata key goes through the same allowlist regex
        # used by ``search``'s filter path (defence-in-depth even
        # though the values themselves are bound as $-params).
        conditions: list[str] = []
        params: list[str] = []
        scoped_filter = exact_branch_filter(filter_metadata)
        for idx, (key, value) in enumerate(scoped_filter.items(), start=1):
            validate_identifier(key, "metadata filter key")
            if value is None:
                # ``str(None)`` would silently produce the literal
                # string ``"None"``, which matches no real metadata
                # value. The DELETE would succeed with 0 rows
                # affected and the caller would believe the wipe
                # completed — leaving stale vectors in place.
                # Reject explicitly so the bug fails loudly.
                raise ValueError(
                    f"delete_by_metadata filter value for key {key!r} is None — "
                    "metadata predicates must be explicit string-coercible values."
                )
            conditions.append(f"metadata->>'{key}' = ${idx}")
            params.append(str(value))
        where_clause = " AND ".join(conditions)
        delete_sql = f"DELETE FROM {table} WHERE {where_clause}"  # nosec B608 -- table validated, key validated, values $-bound
        async with pool.acquire() as conn:
            result = await conn.execute(delete_sql, *params)  # noqa: E501  # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            return int(result.split()[-1])

    async def close(self) -> None:
        if self._pool:
            await self._pool.close()
            self._pool = None
