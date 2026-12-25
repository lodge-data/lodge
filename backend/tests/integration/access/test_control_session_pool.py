"""Metering inside a request draws from the control pool, never the request's own.

Handlers holding every connection of the API pool can reach a metered blob
read. If its admission asked the same pool for a second connection, no holder
could finish, nothing would come back until the pool timeout, and every request
on the replica would fail meanwhile, authentication included.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.core.db import session as db_session_module
from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration

REQUEST_POOL = 2


@pytest.fixture
def pools(engine: Engine, monkeypatch):
    request_engine = create_engine(
        engine.url, pool_size=REQUEST_POOL, max_overflow=0, pool_timeout=2
    )
    control_engine = create_engine(engine.url, pool_size=1, max_overflow=1, pool_timeout=2)
    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(request_engine))
    monkeypatch.setattr(
        db_session_module, "_control_session_factory", lambda: Session(control_engine)
    )
    yield
    request_engine.dispose()
    control_engine.dispose()


def test_requests_holding_every_connection_still_meter_their_blob_reads(pools, tmp_path):
    raw = LocalFilesystemBackend(tmp_path)
    raw.put(f"tenants/{DEFAULT_TEST_TENANT_ID}/blob", b"bytes")
    storage = TenantScopedBackend(MeteredStorageBackend(raw))
    all_holding = threading.Barrier(REQUEST_POOL, timeout=10)
    results: list[object] = []

    def request() -> None:
        try:
            with tenant_scope(DEFAULT_TEST_TENANT_ID), get_session() as session:
                session.execute(text("SELECT 1"))
                all_holding.wait()
                results.append(storage.get("blob"))
        except Exception as exc:  # noqa: BLE001 - the assertion reports it
            results.append(exc)

    threads = [threading.Thread(target=request) for _ in range(REQUEST_POOL)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert results == [b"bytes"] * REQUEST_POOL


def test_a_worker_actor_holding_its_only_connection_still_meters(engine, monkeypatch, tmp_path):
    from backend.config import settings
    from backend.workers import runtime

    monkeypatch.setattr(settings, "database_url", engine.url.render_as_string(hide_password=False))
    monkeypatch.setattr(settings, "worker_database_pool_size", 1)
    monkeypatch.setattr(settings, "worker_database_max_overflow", 0)
    monkeypatch.setattr(settings, "worker_control_pool_size", 1)
    monkeypatch.setattr(settings, "worker_control_max_overflow", 0)
    monkeypatch.setattr(runtime, "_engine", None)
    monkeypatch.setattr(runtime, "_control_engine", None)
    monkeypatch.setattr(db_session_module, "_session_factory", runtime.get_session)
    monkeypatch.setattr(db_session_module, "_control_session_factory", runtime.get_control_session)
    raw = LocalFilesystemBackend(tmp_path)
    raw.put(f"tenants/{DEFAULT_TEST_TENANT_ID}/blob", b"bytes")
    storage = TenantScopedBackend(MeteredStorageBackend(raw))
    try:
        with tenant_scope(DEFAULT_TEST_TENANT_ID), get_session() as session:
            session.execute(text("SELECT 1"))
            assert storage.get("blob") == b"bytes"
    finally:
        runtime.get_engine().dispose()
        runtime.get_control_engine().dispose()


@pytest.fixture
def lodge_funded_model(engine: Engine, monkeypatch):
    """A committed Lodge-funded embedding model the one-connection pool can see."""
    import uuid

    from backend.config import settings
    from backend.models.pipelines.llm_models import LLMModel
    from backend.models.usage.admissions import UsageAdmission

    model_id = f"pool-test-{uuid.uuid4().hex[:8]}"
    with Session(engine) as session:
        model = LLMModel(
            provider="openai",
            model_id=model_id,
            display_name="Pool test",
            enabled=True,
            supports_tools=False,
            supports_embedding=True,
            input_price_per_1m=1,
            output_price_per_1m=0,
        )
        session.add(model)
        session.commit()
        model_row_id = model.id
    monkeypatch.setattr(settings, "default_tenant_ai_funding", {"included_monthly_usd": 10})
    monkeypatch.setattr(settings, "provider_openai_api_key", "platform-test-key")
    yield model_id
    with Session(engine) as session:
        for admission in session.exec(
            select(UsageAdmission).where(UsageAdmission.tenant_id == DEFAULT_TEST_TENANT_ID)
        ).all():
            if (admission.details or {}).get("model") == model_id:
                session.delete(admission)
        session.delete(session.get(LLMModel, model_row_id))
        session.commit()


def test_lodge_funded_ai_admission_fits_a_one_connection_control_pool(
    engine, monkeypatch, lodge_funded_model
):
    """Resolution workers run a 1 + 0 control pool.

    Admission held that one connection while the platform-credential lookup
    asked for a second one to check whether the tenant is customer-only. That
    check is cached for five seconds, so a run embedded until one request
    outlived the cache, then waited out the pool timeout and failed.
    """
    from backend.core.llm import funded_client
    from backend.core.llm.config import AgentConfig
    from backend.models.usage.admissions import UsageAdmission
    from backend.modules.metering.customer_ai import clear_customer_only_cache

    control_engine = create_engine(engine.url, pool_size=1, max_overflow=0, pool_timeout=2)
    monkeypatch.setattr(
        db_session_module, "_control_session_factory", lambda: Session(control_engine)
    )
    clear_customer_only_cache()
    agent = AgentConfig(
        api_key="caller-key", base_url=None, provider="openai", model=lodge_funded_model
    )
    try:
        with tenant_scope(DEFAULT_TEST_TENANT_ID):
            call = funded_client.admit(agent, purpose="embedding")
            assert call is not None
            funded_client.finish(call, {"input_tokens": 3, "output_tokens": 0})
    finally:
        control_engine.dispose()

    assert call.payer == "lodge"
    assert call.agent.api_key == "platform-test-key"
    with Session(engine) as session:
        assert session.get(UsageAdmission, call.admission_id).status == "completed"
