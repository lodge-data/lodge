"""Behavioral tests for the pgvector branch boundary."""

from __future__ import annotations

import json
import uuid

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.vectors.base import VectorRecord
from backend.core.vectors.pgvector import PgVectorStore

pytestmark = pytest.mark.unit


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class _Connection:
    def __init__(self) -> None:
        self.executemany_args = []
        self.execute_args = []
        self.fetch_args = []
        self.rows = []

    def transaction(self):
        return _Transaction()

    async def executemany(self, query, args):
        self.executemany_args.append((query, args))

    async def execute(self, query, *args):
        self.execute_args.append((query, args))
        return "DELETE 1"

    async def fetch(self, query, *args):
        self.fetch_args.append((query, args))
        return self.rows


class _Acquire:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, *_args):
        return None


class _Pool:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    def acquire(self):
        return _Acquire(self.connection)


def _store(connection: _Connection) -> PgVectorStore:
    store = PgVectorStore("postgresql://unused", min_size=1, max_size=1)
    store._pool = _Pool(connection)  # type: ignore[assignment]
    return store


@pytest.mark.asyncio
async def test_upsert_uses_collision_proof_physical_ids_and_metadata() -> None:
    connection = _Connection()
    store = _store(connection)
    branch_id = uuid.uuid4()
    record = VectorRecord(
        id="logical-record",
        embedding=[1.0, 0.0],
        metadata={"project_id": "project"},
        content="branch-only content",
    )

    with selected_branch_scope(branch_id):
        assert await store.upsert_in_collection("document_embeddings", [record]) == 1

    _, args = connection.executemany_args[0]
    physical_id, _, raw_metadata, content = args[0]
    metadata = json.loads(raw_metadata)
    assert physical_id == f"{branch_id}:logical-record"
    assert metadata["branch_namespace"] == str(branch_id)
    assert metadata["logical_id"] == "logical-record"
    assert content == "branch-only content"


@pytest.mark.asyncio
async def test_search_filters_main_from_branches_and_excludes_siblings() -> None:
    connection = _Connection()
    store = _store(connection)
    branch_id = uuid.uuid4()

    await store.search_in_collection(
        "document_embeddings",
        [1.0, 0.0],
        filter_metadata={"project_id": "project"},
    )
    _, main_args = connection.fetch_args[-1]
    assert main_args[-1] == ["main"]

    with selected_branch_scope(branch_id):
        await store.search_in_collection(
            "document_embeddings",
            [1.0, 0.0],
            filter_metadata={"project_id": "project"},
        )
    query, branch_args = connection.fetch_args[-1]
    assert "lodge_vector_candidate_ids" in query
    assert branch_args[-1] == ["main", str(branch_id)]


@pytest.mark.asyncio
async def test_deletes_are_exactly_branch_scoped() -> None:
    connection = _Connection()
    store = _store(connection)
    branch_id = uuid.uuid4()

    with selected_branch_scope(branch_id):
        assert await store.delete_in_collection("entity_embeddings", ["entity-1"]) == 1
        assert (
            await store.delete_by_metadata_in_collection(
                "entity_embeddings",
                {"project_id": "project"},
            )
            == 1
        )

    id_query, id_args = connection.execute_args[0]
    assert "metadata->>'branch_namespace' = $2" in id_query
    assert id_args == ([f"{branch_id}:entity-1"], str(branch_id))

    metadata_query, metadata_args = connection.execute_args[1]
    assert "metadata->>'branch_namespace'" in metadata_query
    assert str(branch_id) in metadata_args
