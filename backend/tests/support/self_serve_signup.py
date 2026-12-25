"""Shared setup for self-serve signup tests.

``configure_self_serve_signup`` turns on everything Free signup needs (email,
the realtime service token, metering, tenant-scoped storage) and routes
storage metering around the savepoint-isolated test connection.
``seed_free_ai_models`` adds the model rows and provider keys the Free plan's
monthly AI credit is granted on. ``request_signup`` stores an email request,
``legacy_verified_request`` a request waiting for an operator, and
``register_accepting_admin`` adds the operator that accepts it.
"""

from __future__ import annotations

import uuid
from contextlib import nullcontext

import pytest
from sqlalchemy import func
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION, create_or_refresh_signup
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

ACCEPTING_ADMIN_ID = uuid.UUID("10000000-0000-4000-8000-000000000001")
ACCEPTING_ADMIN_EMAIL = "operator@lodge.example"
IDEA = "Monitor supplier delays and produce a daily exception briefing."


def signup_tenants():
    """Tenants this test created: not the default one, nor any another test committed."""
    return select(Tenant).where(
        Tenant.id != DEFAULT_TEST_TENANT_ID,
        Tenant.created_at >= func.transaction_timestamp(),
    )


def configure_self_serve_signup(
    monkeypatch: pytest.MonkeyPatch, *, real_credits: bool = False
) -> None:
    """``real_credits`` checks the Free AI model at signup instead of skipping the check."""
    monkeypatch.setattr(settings, "cors_origins", ["https://lodgelabs.ai"])
    if not real_credits:
        monkeypatch.setattr(
            "backend.modules.tenants.self_serve_credits.check_signup_credits", lambda session: None
        )
    monkeypatch.setattr(settings, "self_serve_enabled", True)
    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    monkeypatch.setattr(settings, "platform_email_api_key", "re-test")
    monkeypatch.setattr(settings, "platform_email_from_address", "Lodge <hello@example.com>")
    monkeypatch.setattr(settings, "frontend_url", "https://app.lodge.example")
    monkeypatch.setattr(settings, "realtime_service_token", "r" * 64)
    # These savepoint-isolated tests commit through one connection; storage
    # metering opens another, which cannot see the new tenant until teardown.
    for target in (
        "backend.core.tables.iceberg.metered_fileio.resource_operation",
        "backend.core.tables.iceberg.metered_fileio.storage_capacity",
        "backend.core.tables.iceberg.metered_fileio.storage_release",
        "backend.modules.object_storage.metering.resource_operation",
        "backend.modules.object_storage.capacity.storage_capacity",
        "backend.modules.object_storage.capacity.storage_release",
    ):
        monkeypatch.setattr(target, lambda **_kwargs: nullcontext())


def seed_free_ai_models(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """The included chat model and embedding model the Free AI credit is granted on."""
    monkeypatch.setattr(settings, "provider_azure_openai_api_key", "test-azure")
    monkeypatch.setattr(settings, "provider_azure_openai_api_base", "https://azure.example.org")
    monkeypatch.setattr(settings, "provider_openai_api_key", "test-embeddings")
    monkeypatch.setattr(settings, "openai_embedding_model", "openai:text-embedding-3-small")
    for provider, model, embedding in (
        ("azure_openai", "gpt-6.1-terra", False),
        ("openai", "text-embedding-3-small", True),
    ):
        if session.exec(
            select(LLMModel).where(LLMModel.provider == provider, LLMModel.model_id == model)
        ).first():
            continue
        session.add(
            LLMModel(
                provider=provider,
                model_id=model,
                display_name=model,
                enabled=True,
                supports_tools=not embedding,
                supports_vision=not embedding,
                supports_embedding=embedding,
                embedding_dimensions=1536 if embedding else None,
                input_price_per_1m=1,
                output_price_per_1m=5,
            )
        )
    session.flush()


def configure_operations_starter(monkeypatch: pytest.MonkeyPatch, session_factory) -> None:
    """Settings the operations starter's app and materialization runs need in tests."""

    monkeypatch.setattr(
        settings,
        "basemap_style_urls",
        {"LIGHT": "https://tiles.example.com/styles/positron"},
    )
    monkeypatch.setattr(settings, "basemap_tile_templates", {})
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)


def register_accepting_admin(session: Session) -> None:
    session.add(
        User(
            id=ACCEPTING_ADMIN_ID,
            email=ACCEPTING_ADMIN_EMAIL,
            display_name="Lodge operator",
            is_admin=True,
            is_active=True,
            auth_provider="local",
        )
    )
    session.commit()


def request_signup(
    session: Session,
    *,
    email: str = "alex@northstar.example",
    display_name: str | None = "Alex Morgan",
    idea: str | None = IDEA,
    terms_version: str = CURRENT_TERMS_VERSION,
    starting_use_case: str | None = None,
) -> tuple[SelfServeSignup, str]:
    return create_or_refresh_signup(
        session,
        email=email,
        display_name=display_name,
        intended_workflow=idea,
        terms_version=terms_version,
        referral_source="Search",
        starting_use_case=starting_use_case,
    )


def legacy_verified_request(session: Session, **kwargs: object) -> SelfServeSignup:
    """A request verified before signup created organizations, waiting for an operator."""
    row, _token = request_signup(session, **kwargs)  # type: ignore[arg-type]
    row.status = "verified"
    row.verified_at = row.terms_accepted_at
    session.add(row)
    session.commit()
    session.refresh(row)
    return row
