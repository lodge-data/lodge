"""Search and indexing pick up a search model connected after the API started.

One shared embedder is built at startup and never rebuilt. These tests keep
that instance and change only what is connected: no model, then a deployment
model, then a customer-only organization's own model.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator

import asyncpg
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.api.search as search_api
from backend.core.embeddings import factory
from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder, search_model_connected
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.llm import dispatch
from backend.core.llm.config import EmbeddingConfig
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.settings.tenant_store import set_tenant_override
from backend.core.vectors.base import VectorSearchResult
from backend.core.vectors.collections import DOCUMENT_VECTOR_COLLECTION
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document
from backend.models.pipelines.llm_models import LLMModel
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.asset_graph.assets.document_vector_queue import (
    DOCUMENT_VECTORS_ASSET,
    SEARCH_MODEL_CONNECTED_SOURCE,
    queue_documents_awaiting_search_model,
)
from backend.modules.metering.customer_ai import clear_customer_only_cache

pytestmark = pytest.mark.integration

PLATFORM_KEY = "sk-deployment"
CUSTOMER_KEY = "sk-customer-own"


class _Embedder:
    """Stands in for a provider client; its vectors name the key it was built with."""

    def __init__(self, config: EmbeddingConfig) -> None:
        self.key = config.api_key

    async def embed_query(self, query: str) -> list[float]:
        return [float(len(self.key)), 0.0, 0.0, 0.0]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(self.key)), 0.0, 0.0, 0.0] for _ in texts]

    def dimension(self) -> int:
        return 4

    def supports_batch(self) -> bool:
        return False


class _Vectors:
    def __init__(self) -> None:
        self.queries: list[list[float]] = []

    async def ensure_collection(self, name: str, dimension: int) -> None:
        return None

    async def search(self, query_vector, top_k=10, filter_metadata=None, tenant_id=None):
        self.queries.append(query_vector)
        return [
            VectorSearchResult(
                id=str(uuid.uuid4()),
                score=0.9,
                content="Quarterly revenue grew.",
                metadata={"filename": "report.pdf", "chunk_index": 0},
            )
        ]


class _DeploymentModel:
    """The deployment's embedding model; ``None`` until one is connected."""

    def __init__(self) -> None:
        self.config: EmbeddingConfig | None = None

    def connect(self) -> None:
        self.config = EmbeddingConfig(
            api_key=PLATFORM_KEY,
            base_url=None,
            model="text-embedding-3-small",
            dimensions=4,
            provider="openai",
        )

    def lookup(self, _session, *, enforce_spend_limits: bool = True) -> EmbeddingConfig:
        if self.config is None:
            raise dispatch.EmbeddingModelMissingError()
        return self.config


@pytest.fixture
def deployment(monkeypatch: pytest.MonkeyPatch) -> _DeploymentModel:
    model = _DeploymentModel()
    monkeypatch.setattr(dispatch, "get_active_embedder", model.lookup)
    monkeypatch.setattr(factory, "build_embedding_provider", _Embedder)
    return model


@pytest.fixture
def vectors(monkeypatch: pytest.MonkeyPatch, deployment: _DeploymentModel) -> Iterator[_Vectors]:
    store = _Vectors()
    # Built once, as at startup, and kept for every case below.
    monkeypatch.setattr(search_api, "_embedder", TenantRoutingEmbedder())
    monkeypatch.setattr(search_api, "_vectors", store)
    clear_customer_only_cache()
    yield store
    clear_customer_only_cache()


def _search(client: TestClient, project: Project):
    return client.post(
        "/api/search/query", json={"query": "revenue", "project_id": str(project.id)}
    )


def _make_customer_only(session: Session, project: Project) -> Tenant:
    tenant = session.get(Tenant, project.tenant_id)
    assert tenant is not None
    tenant.settings_json = {
        **(tenant.settings_json or {}),
        "ai_funding": {"mode": "customer_only", "included_monthly_usd": 0},
    }
    session.add(tenant)
    session.commit()
    clear_customer_only_cache(tenant.id)
    return tenant


def _connect_customer_embedding(session: Session, tenant: Tenant) -> None:
    row = session.exec(
        select(LLMModel).where(
            LLMModel.provider == "openai", LLMModel.model_id == "text-embedding-3-small"
        )
    ).first() or LLMModel(
        provider="openai", model_id="text-embedding-3-small", display_name="Embedding"
    )
    row.enabled = True
    row.supports_embedding = True
    session.add(row)
    set_tenant_override(session, tenant.id, "provider_openai_api_key", CUSTOMER_KEY, "test")
    set_tenant_override(
        session, tenant.id, "openai_embedding_model", "openai:text-embedding-3-small", "test"
    )
    session.commit()
    clear_customer_only_cache(tenant.id)


def test_search_with_no_model_is_the_ai_settings_refusal(
    admin_client: TestClient, project: Project, vectors: _Vectors
) -> None:
    response = _search(admin_client, project)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "ai_not_configured"
    assert detail["capability"] == "embedding"
    assert detail["settings_path"] == "/admin/ai"
    assert vectors.queries == []


def test_rag_with_no_model_is_the_ai_settings_refusal(
    admin_client: TestClient,
    project: Project,
    vectors: _Vectors,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(search_api, "_answer_agent", lambda _session: object())

    response = admin_client.post(
        "/api/search/rag", json={"query": "revenue", "project_id": str(project.id)}
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["capability"] == "embedding"


def test_deployment_model_connected_after_boot_serves_search_at_once(
    admin_client: TestClient,
    project: Project,
    vectors: _Vectors,
    deployment: _DeploymentModel,
) -> None:
    assert _search(admin_client, project).status_code == 409

    deployment.connect()
    response = _search(admin_client, project)

    assert response.status_code == 200, response.text
    assert response.json()["results"][0]["filename"] == "report.pdf"
    assert vectors.queries == [[float(len(PLATFORM_KEY)), 0.0, 0.0, 0.0]]


def test_customer_only_model_connected_after_boot_serves_search_on_its_key(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    vectors: _Vectors,
    deployment: _DeploymentModel,
) -> None:
    # The deployment has a model, but a customer-only organization never uses it.
    deployment.connect()
    tenant = _make_customer_only(db_session, project)
    refused = _search(admin_client, project)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["capability"] == "embedding"

    _connect_customer_embedding(db_session, tenant)
    response = _search(admin_client, project)

    assert response.status_code == 200, response.text
    assert vectors.queries == [[float(len(CUSTOMER_KEY)), 0.0, 0.0, 0.0]]


def test_ingestion_waits_without_a_model_and_indexes_once_one_is_connected(
    db_session: Session, project: Project, deployment: _DeploymentModel
) -> None:
    pipeline = IngestionPipeline(
        embedder=TenantRoutingEmbedder(), vectors=_Vectors(), session_factory=lambda: None
    )

    with tenant_scope(project.tenant_id):
        waiting = asyncio.run(pipeline._document_vectors())
        deployment.connect()
        ready = asyncio.run(pipeline._document_vectors())

    assert waiting is None
    assert ready is pipeline.vectors


def _pending_document(session: Session, project: Project) -> Document:
    document = Document(
        title="Uploaded before AI",
        source_path=f"before-ai-{uuid.uuid4().hex[:6]}.pdf",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="pending_embedding",
        processing_error="Embedding provider not configured",
        original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
    )
    session.add(document)
    session.commit()
    return document


def _vectors_run(session: Session, document: Document) -> AssetGraphExecution | None:
    return session.exec(
        select(AssetGraphExecution)
        .where(AssetGraphExecution.asset_key == DOCUMENT_VECTORS_ASSET)
        .where(AssetGraphExecution.partition_key == str(document.id))
        .execution_options(include_all_project_branches=True)
    ).first()


def test_sweep_indexes_earlier_uploads_once_a_model_is_connected(
    db_session: Session, project: Project, deployment: _DeploymentModel
) -> None:
    document = _pending_document(db_session, project)

    waiting = queue_documents_awaiting_search_model(db_session)
    assert waiting["queued"] == 0
    assert waiting["organizations_waiting"] >= 1
    assert _vectors_run(db_session, document) is None

    deployment.connect()
    queued = queue_documents_awaiting_search_model(db_session)

    assert queued["queued"] >= 1
    run = _vectors_run(db_session, document)
    assert run is not None
    assert run.status == AssetGraphExecutionStatus.QUEUED
    assert run.source == SEARCH_MODEL_CONNECTED_SOURCE
    assert run.tenant_id == project.tenant_id


def test_sweep_leaves_queued_and_failed_runs_alone_and_requeues_finished_waits(
    db_session: Session, project: Project, deployment: _DeploymentModel
) -> None:
    deployment.connect()
    document = _pending_document(db_session, project)
    queue_documents_awaiting_search_model(db_session)
    run = _vectors_run(db_session, document)
    assert run is not None

    def requeued() -> bool:
        before = run.updated_at
        queue_documents_awaiting_search_model(db_session)
        db_session.refresh(run)
        return run.status == AssetGraphExecutionStatus.QUEUED and run.updated_at != before

    # Already queued: nothing to add.
    assert requeued() is False

    # Failed after its retries: left for the operator backfill, not retried every tick.
    run.status = AssetGraphExecutionStatus.DEAD_LETTER
    db_session.add(run)
    db_session.commit()
    assert requeued() is False
    assert run.status == AssetGraphExecutionStatus.DEAD_LETTER

    # Finished while no model was connected, so the document still waits: queued again.
    run.status = AssetGraphExecutionStatus.SUCCEEDED
    db_session.add(run)
    db_session.commit()
    queue_documents_awaiting_search_model(db_session)
    db_session.refresh(run)
    assert run.status == AssetGraphExecutionStatus.QUEUED


def test_upload_notice_and_ingestion_agree_on_a_customer_only_organization(
    db_session: Session, project: Project, deployment: _DeploymentModel
) -> None:
    deployment.connect()
    tenant = _make_customer_only(db_session, project)
    with tenant_scope(tenant.id):
        assert search_model_connected(db_session) is False
    _connect_customer_embedding(db_session, tenant)
    with tenant_scope(tenant.id):
        assert search_model_connected(db_session) is True


class _CollectionStore:
    """Records chunk-id deletes against a named collection table."""

    def __init__(self, *, missing_table: bool = False) -> None:
        self.missing_table = missing_table
        self.deleted: list[tuple[str, list[str]]] = []

    async def delete_in_collection(self, collection: str, ids: list[str]) -> int:
        if self.missing_table:
            raise asyncpg.exceptions.UndefinedTableError("relation does not exist")
        self.deleted.append((collection, ids))
        return len(ids)


def test_purged_chunks_leave_the_index_with_no_search_model_connected(
    monkeypatch: pytest.MonkeyPatch, deployment: _DeploymentModel
) -> None:
    store = _CollectionStore()
    monkeypatch.setattr(search_api, "_embedder", TenantRoutingEmbedder())
    monkeypatch.setattr(search_api, "_vectors", store)

    deleted = asyncio.run(search_api.delete_document_chunk_vectors(["chunk-a", "chunk-b"]))

    assert deleted == 2
    assert store.deleted == [(DOCUMENT_VECTOR_COLLECTION, ["chunk-a", "chunk-b"])]


def test_purge_before_any_document_was_indexed_deletes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(search_api, "_vectors", _CollectionStore(missing_table=True))

    assert asyncio.run(search_api.delete_document_chunk_vectors(["chunk-a"])) == 0


def test_research_capabilities_report_a_model_connected_after_boot(
    admin_client: TestClient, deployment: _DeploymentModel
) -> None:
    before = admin_client.get("/api/research/capabilities")
    assert before.status_code == 200, before.text
    assert before.json()["embeddings_configured"] is False

    deployment.connect()
    after = admin_client.get("/api/research/capabilities").json()

    assert after["embeddings_configured"] is True
    assert after["embeddings_detail"] == "openai:text-embedding-3-small"
