"""Vector candidate lookups retain the caller's complete metadata scope."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

pytestmark = pytest.mark.unit


class _Recorder:
    """Stand-in for an asyncpg connection that records the SQL and
    parameters of the last ``fetch`` call without executing it."""

    def __init__(self) -> None:
        self.last_sql: str | None = None
        self.last_params: tuple[Any, ...] = ()
        self.executed: list[str] = []

    async def fetch(self, sql: str, *params: Any):  # noqa: D401
        self.last_sql = sql
        self.last_params = params
        return []

    async def execute(self, sql: str, *params: Any) -> str:
        self.executed.append(sql)
        return "OK"

    async def fetchval(self, sql: str) -> int:
        self.executed.append(sql)
        return 1


class _PoolCtx:
    def __init__(self, conn: _Recorder) -> None:
        self._conn = conn

    async def __aenter__(self) -> _Recorder:
        return self._conn

    async def __aexit__(self, *exc) -> None:
        return None


class _Pool:
    def __init__(self, conn: _Recorder) -> None:
        self._conn = conn

    def acquire(self) -> _PoolCtx:
        return _PoolCtx(self._conn)


@pytest.mark.asyncio
async def test_collection_bound_search_uses_bound_table_without_mutating_parent() -> None:
    from backend.core.vectors.pgvector import PgVectorStore

    store = PgVectorStore(connection_string="postgresql://unused")
    conn = _Recorder()
    store._pool = _Pool(conn)  # type: ignore[assignment]
    store._collection = "document_embeddings"

    workspace_vectors = store.collection("document_workspace_embeddings", 1536)
    project = uuid.uuid4()
    await workspace_vectors.search(
        query_vector=[0.1, 0.2],
        top_k=5,
        filter_metadata={"project_id": str(project)},
        tenant_id=None,
    )

    assert conn.last_sql is not None
    assert 'FROM "document_workspace_embeddings"' in conn.last_sql
    assert store._collection == "document_embeddings"


@pytest.mark.asyncio
async def test_search_adds_tenant_predicate() -> None:
    from backend.core.vectors.pgvector import PgVectorStore

    store = PgVectorStore(connection_string="postgresql://unused")
    conn = _Recorder()
    store._pool = _Pool(conn)  # type: ignore[assignment]
    store._collection = "vector_store"

    tenant = uuid.uuid4()
    project = uuid.uuid4()
    await store.search(
        query_vector=[0.1, 0.2],
        top_k=5,
        filter_metadata={"project_id": str(project)},
        tenant_id=tenant,
    )

    assert conn.last_sql is not None
    assert "lodge_vector_candidate_ids" in conn.last_sql
    assert json.loads(conn.last_params[3]) == {"project_id": str(project), "tenant_id": str(tenant)}


@pytest.mark.asyncio
async def test_search_omits_tenant_predicate_when_unset() -> None:
    from backend.core.vectors.pgvector import PgVectorStore

    store = PgVectorStore(connection_string="postgresql://unused")
    conn = _Recorder()
    store._pool = _Pool(conn)  # type: ignore[assignment]
    store._collection = "vector_store"

    project = uuid.uuid4()
    await store.search(
        query_vector=[0.1, 0.2],
        top_k=5,
        filter_metadata={"project_id": str(project)},
        tenant_id=None,
    )

    assert conn.last_sql is not None
    assert json.loads(conn.last_params[3]) == {"project_id": str(project)}


@pytest.mark.asyncio
async def test_search_rejects_unscoped_query() -> None:
    # Pin: a search with neither tenant_id nor project_id raises
    # rather than silently returning rows across every tenant.
    from backend.core.vectors.pgvector import PgVectorStore

    store = PgVectorStore(connection_string="postgresql://unused")
    store._pool = _Pool(_Recorder())  # type: ignore[assignment]
    store._collection = "vector_store"

    with pytest.raises(ValueError, match="tenant_id, project_id, or both"):
        await store.search(query_vector=[0.1], top_k=5, filter_metadata=None, tenant_id=None)


@pytest.mark.asyncio
async def test_search_with_only_tenant_filter() -> None:
    from backend.core.vectors.pgvector import PgVectorStore

    store = PgVectorStore(connection_string="postgresql://unused")
    conn = _Recorder()
    store._pool = _Pool(conn)  # type: ignore[assignment]
    store._collection = "vector_store"

    tenant = uuid.uuid4()
    await store.search(
        query_vector=[0.1, 0.2],
        top_k=5,
        filter_metadata=None,
        tenant_id=tenant,
    )

    assert conn.last_sql is not None
    assert json.loads(conn.last_params[3]) == {"tenant_id": str(tenant)}
