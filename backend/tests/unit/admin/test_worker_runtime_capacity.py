import asyncio
from types import SimpleNamespace

import asyncpg

import backend.core.runtime.sessions as runtime_sessions
import backend.modules.asset_graph.assets.tabular_agent_entities as tabular_agent_entities
import backend.modules.managed_pipelines.agent_task_runtime as agent_task_runtime
import backend.modules.managed_pipelines.agent_task_runtime_loop as agent_task_runtime_loop
import backend.workers.runtime as runtime
from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS
from backend.core.db.async_access import initialize_runtime_connection, setup_access_connection
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ontology.agents.semantic import ENTITY_COLLECTION
from backend.core.vectors.base import VectorRecord
from backend.core.vectors.collection_vector_store import CollectionVectorStore
from backend.core.vectors.collections import DOCUMENT_VECTOR_COLLECTION, document_vector_store
from backend.workers.audit import streaming as audit_streaming
from backend.workers.documents import workspace_reextract


def test_worker_sql_engine_uses_bounded_pool_settings(monkeypatch) -> None:
    created: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        runtime,
        "settings",
        SimpleNamespace(
            database_url="postgresql+asyncpg://db.example/lodge",
            debug=True,
            worker_database_pool_size=1,
            worker_database_max_overflow=0,
        ),
    )
    monkeypatch.setattr(
        "sqlmodel.create_engine",
        lambda url, **kwargs: created.append((url, kwargs)) or object(),
    )
    monkeypatch.setattr(runtime, "_engine", None)

    runtime.get_engine()

    assert created == [
        (
            "postgresql://db.example/lodge",
            {
                "pool_size": 1,
                "max_overflow": 0,
                "pool_pre_ping": True,
                "pool_recycle": 300,
                "pool_use_lifo": True,
                "connect_args": {**PG_KEEPALIVE_CONNECT_ARGS, "connect_timeout": 10},
            },
        )
    ]


def test_worker_vector_store_uses_thread_local_pool_bounds(monkeypatch) -> None:
    created: list[dict[str, object]] = []

    class _VectorStore:
        def __init__(self, **kwargs) -> None:
            created.append(kwargs)

        def terminate(self) -> None:
            return None

    monkeypatch.setattr(
        runtime,
        "settings",
        SimpleNamespace(
            pgvector_connection_string="postgresql://db.example/lodge",
            worker_vector_pool_min_size=1,
            worker_vector_pool_max_size=1,
        ),
    )
    monkeypatch.setattr(runtime, "PgVectorStore", _VectorStore)
    monkeypatch.setattr(runtime._loop_local, "vectors", None, raising=False)
    monkeypatch.setattr(runtime._loop_local, "vectors_loop", None, raising=False)

    first = runtime.get_vector_store()
    second = runtime.get_vector_store()

    assert first is second
    assert created == [
        {
            "connection_string": "postgresql://db.example/lodge",
            "min_size": 1,
            "max_size": 1,
        }
    ]


def test_managed_agent_vector_store_uses_worker_pool_bounds(monkeypatch) -> None:
    vectors = object()
    monkeypatch.setattr(runtime, "get_vector_store", lambda: vectors)

    result = agent_task_runtime_loop._run_async(agent_task_runtime._worker_vector_store())

    assert result is vectors


def test_sequential_managed_tasks_initialize_one_pool_on_their_execution_loop(
    monkeypatch,
) -> None:
    created: list[tuple[asyncio.AbstractEventLoop, dict[str, object]]] = []

    class _Pool:
        def terminate(self) -> None:
            return None

    async def create_pool(**kwargs):
        created.append((asyncio.get_running_loop(), kwargs))
        return _Pool()

    monkeypatch.setattr(asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(
        runtime,
        "settings",
        SimpleNamespace(
            pgvector_connection_string="postgresql://db.example/lodge",
            worker_vector_pool_min_size=1,
            worker_vector_pool_max_size=1,
        ),
    )
    monkeypatch.delattr(runtime._loop_local, "vectors", raising=False)
    monkeypatch.delattr(runtime._loop_local, "vectors_loop", raising=False)

    async def acquire_and_initialize():
        store = await agent_task_runtime._worker_vector_store()
        await store._get_pool()
        return store, asyncio.get_running_loop()

    first, first_loop = agent_task_runtime_loop._run_async(acquire_and_initialize())
    second, second_loop = agent_task_runtime_loop._run_async(acquire_and_initialize())

    assert first is second
    assert first_loop is second_loop is runtime.get_loop()
    assert created == [
        (
            first_loop,
            {
                "dsn": "postgresql://db.example/lodge",
                "min_size": 1,
                "max_size": 1,
                "setup": setup_access_connection,
                "init": initialize_runtime_connection,
            },
        )
    ]
    first.terminate()
    del runtime._loop_local.vectors
    del runtime._loop_local.vectors_loop


def test_running_loop_managed_tasks_reuse_one_durable_pool(monkeypatch) -> None:
    created: list[tuple[asyncio.AbstractEventLoop, dict[str, object]]] = []

    class _Pool:
        def terminate(self) -> None:
            return None

    async def create_pool(**kwargs):
        created.append((asyncio.get_running_loop(), kwargs))
        return _Pool()

    monkeypatch.setattr(asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(
        runtime,
        "settings",
        SimpleNamespace(
            pgvector_connection_string="postgresql://db.example/lodge",
            worker_vector_pool_min_size=1,
            worker_vector_pool_max_size=1,
        ),
    )

    async def acquire_and_initialize():
        store = await agent_task_runtime._worker_vector_store()
        await store._get_pool()
        return store, asyncio.get_running_loop()

    async def cleanup() -> None:
        store = getattr(runtime._loop_local, "vectors", None)
        if store is not None:
            store.terminate()
        for name in ("vectors", "vectors_loop"):
            if hasattr(runtime._loop_local, name):
                delattr(runtime._loop_local, name)

    async def caller():
        first = agent_task_runtime_loop._run_async(acquire_and_initialize())
        second = agent_task_runtime_loop._run_async(acquire_and_initialize())
        agent_task_runtime_loop._run_async(cleanup())
        return first, second

    (first, first_loop), (second, second_loop) = asyncio.run(caller())

    assert first is second
    assert first_loop is second_loop
    assert created == [
        (
            first_loop,
            {
                "dsn": "postgresql://db.example/lodge",
                "min_size": 1,
                "max_size": 1,
                "setup": setup_access_connection,
                "init": initialize_runtime_connection,
            },
        )
    ]


def test_shared_worker_pool_views_keep_document_and_entity_writes_isolated(
    monkeypatch,
) -> None:
    calls: list[tuple[str, str]] = []

    class _Parent:
        def collection(self, name: str, dimension: int) -> CollectionVectorStore:
            return CollectionVectorStore(self, name, dimension)

        async def ensure_collection_exists(self, name: str, _dimension: int) -> None:
            calls.append(("ensure", name))

        async def upsert_in_collection(self, name: str, _records: list[VectorRecord]) -> int:
            calls.append(("upsert", name))
            return 1

    class _Embedder(EmbeddingProvider):
        def dimension(self) -> int:
            return 3

        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            return [[0.0, 0.0, 0.0] for _text in texts]

        async def embed_query(self, _query: str) -> list[float]:
            return [0.0, 0.0, 0.0]

    parent = _Parent()
    monkeypatch.setattr(runtime, "get_vector_store", lambda: parent)
    pipeline = IngestionPipeline(
        embedder=_Embedder(),
        vectors=runtime.get_vector_store(),
        session_factory=lambda: None,
    )
    entity_vectors = tabular_agent_entities._entity_vector_store(3)
    document_asset_vectors = document_vector_store(parent, 3)
    record = VectorRecord(id="id", embedding=[0.0, 0.0, 0.0], metadata={}, content="x")

    async def sequence() -> None:
        pipeline_vectors = await pipeline._document_vectors()
        assert pipeline_vectors is not None
        await entity_vectors.ensure_collection(ENTITY_COLLECTION, 3)
        await entity_vectors.upsert([record])
        await pipeline_vectors.upsert([record])
        await document_asset_vectors.upsert([record])

    asyncio.run(sequence())

    assert calls == [
        ("ensure", DOCUMENT_VECTOR_COLLECTION),
        ("ensure", ENTITY_COLLECTION),
        ("ensure", ENTITY_COLLECTION),
        ("upsert", ENTITY_COLLECTION),
        ("ensure", DOCUMENT_VECTOR_COLLECTION),
        ("upsert", DOCUMENT_VECTOR_COLLECTION),
        ("ensure", DOCUMENT_VECTOR_COLLECTION),
        ("upsert", DOCUMENT_VECTOR_COLLECTION),
    ]


def test_heartbeat_engine_uses_its_budgeted_pool(monkeypatch) -> None:
    created: list[dict[str, object]] = []
    monkeypatch.setattr(
        "backend.config.settings.database_url",
        "postgresql+asyncpg://db.example/lodge",
    )
    monkeypatch.setattr("backend.config.settings.worker_heartbeat_pool_size", 1)
    monkeypatch.setattr("backend.config.settings.worker_heartbeat_max_overflow", 1)
    monkeypatch.setattr(
        "sqlmodel.create_engine",
        lambda _url, **kwargs: created.append(kwargs) or object(),
    )
    monkeypatch.setattr(runtime_sessions, "_heartbeat_engine", None)
    monkeypatch.setattr(runtime_sessions, "_heartbeat_engine_pid", None)

    runtime_sessions.heartbeat_engine()

    assert created == [
        {
            "pool_size": 1,
            "max_overflow": 0,
            "pool_timeout": 5,
            "pool_pre_ping": True,
            "pool_recycle": 1800,
            "connect_args": PG_KEEPALIVE_CONNECT_ARGS,
        }
    ]


def test_progress_engine_uses_its_budgeted_pool(monkeypatch) -> None:
    created: list[dict[str, object]] = []
    monkeypatch.setattr(
        "backend.config.settings.database_url",
        "postgresql+asyncpg://db.example/lodge",
    )
    monkeypatch.setattr("backend.config.settings.worker_progress_pool_size", 1)
    monkeypatch.setattr("backend.config.settings.worker_progress_max_overflow", 1)
    monkeypatch.setattr(
        "sqlmodel.create_engine",
        lambda _url, **kwargs: created.append(kwargs) or object(),
    )
    monkeypatch.setattr(runtime_sessions, "_progress_engine", None)
    monkeypatch.setattr(runtime_sessions, "_progress_engine_pid", None)

    runtime_sessions.progress_engine()

    assert created == [
        {
            "pool_size": 1,
            "max_overflow": 0,
            "pool_timeout": 5,
            "pool_pre_ping": True,
            "pool_recycle": 1800,
            "connect_args": PG_KEEPALIVE_CONNECT_ARGS,
        }
    ]


def test_auxiliary_actors_share_the_budgeted_worker_engine(monkeypatch) -> None:
    engine = object()
    monkeypatch.setattr(runtime, "get_engine", lambda: engine)

    assert audit_streaming._get_engine() is engine
    assert workspace_reextract._get_engine() is engine
