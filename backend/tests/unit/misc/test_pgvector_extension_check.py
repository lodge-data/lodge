"""The vector store must not issue DDL itself.

Collection tables are schema objects and the runtime role owns none, so the
store delegates creation to the owner function ``lodge_ensure_vector_collection``
(migration 0630). The ``vector`` extension is installed by migrations; the
runtime never asks for it, which managed Postgres would refuse anyway.
"""

from __future__ import annotations

import asyncio

import pytest

from backend.core.vectors.pgvector import PGVECTOR_IVFFLAT_MAX_DIMENSIONS, PgVectorStore

pytestmark = pytest.mark.unit


class _Conn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetchval(self, sql: str, *args: object) -> object:
        self.calls.append((sql, args))
        return None

    async def execute(self, sql: str, *args: object) -> str:
        self.calls.append((sql, args))
        return "OK"


class _Acquire:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn

    async def __aenter__(self) -> _Conn:
        return self.conn

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Pool:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn

    def acquire(self) -> _Acquire:
        return _Acquire(self.conn)


def test_collection_creation_is_one_owner_function_call(monkeypatch) -> None:
    conn = _Conn()
    store = PgVectorStore.__new__(PgVectorStore)

    async def _pool() -> _Pool:
        return _Pool(conn)

    monkeypatch.setattr(store, "_get_pool", _pool, raising=False)
    asyncio.run(store.ensure_collection_exists("lodge_chunks", 8))

    assert conn.calls == [
        (
            "SELECT lodge_ensure_vector_collection($1, $2, $3)",
            ("lodge_chunks", 8, PGVECTOR_IVFFLAT_MAX_DIMENSIONS),
        )
    ]
